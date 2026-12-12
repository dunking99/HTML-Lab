#!/usr/bin/env python3
"""Local bridge for the HTML Lab pages in this folder.

- Binds to 127.0.0.1 only.
- Serves any .html file in this folder (default: HTML Lab Template.html), with a
  random per-run token filled in wherever the page contains __BRIDGE_TOKEN__.
- POST /api/ask   plain text reply (Claude Prompt page).
- POST /api/lab   Ask Claude in the lab: one Claude conversation per lab file.
- POST /api/session  start a new conversation, or compact it, for one lab file.
  All run the Claude Code CLI in print mode with all tools disabled. The prompt
  goes to the CLI on stdin, never on the command line.
- Requests need the right Host, an allowed Origin ("null" is a lab file opened
  from disk) and the key. The key is kept in WORKDIR/key.js, which local files
  can load and web pages cannot.

Started at login by ~/Library/LaunchAgents/com.htmllab.claude-bridge.plist.
By hand:  python3 claude_bridge.py   then open http://127.0.0.1:8800/
"""
import html as htmllib
import http.server
import json
import os
import re
import shlex
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import unquote

HOST = "127.0.0.1"
PORT = 8800
HERE = Path(__file__).resolve().parent
DEFAULT_PAGE = "HTML Lab Template.html"
CLAUDE = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
TIMEOUT_SECONDS = 300
MAX_PROMPT_CHARS = 20000
MAX_CONTEXT_CHARS = 60000
WORKDIR = os.path.expanduser("~/.claude-bridge-workdir")
SESSIONS = Path(WORKDIR) / "sessions.json"
TOKEN_PLACEHOLDER = "__BRIDGE_TOKEN__"
ALLOWED_ORIGINS = {"null", f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
LOCK = threading.Lock()

LAB_SYSTEM = (
    "You edit and create visual HTML on an HTML Lab canvas. Reply with one JSON object and nothing "
    "else: no prose, no code fences. Choose one shape:\n"
    '{"action":"replace","html":"..."} to change the selected target. html is the whole replacement '
    "for the target only: one root element with the same tag. Change only what was asked. Keep every "
    "other attribute, class, child and the element order exactly as they are. Use inline styles for "
    "new styling; do not add class names.\n"
    '{"action":"new","designs":[{"name":"short name","w":number,"h":number,"html":"..."}]} for new '
    "designs (1 to 4): each a single root element with inline styles only, sized to w by h px.\n"
    '{"action":"none","message":"..."} if you cannot do it or need to ask something.\n'
    "A switch is a button with aria-pressed. Its on colour is its inline background while on, and "
    "also its data-on-bg attribute: when recolouring a switch, set data-on-bg to the new on colour, "
    "and only change the visible background if it is currently on.\n"
    "No script tags, event-handler attributes, or external images, fonts or links. Do not invent "
    "facts or figures. The HTML given in each request is the current state and overrides anything "
    "earlier in the conversation."
)


def run_claude(prompt, system=None):
    """Run the Claude Code CLI once with tools off. Returns (ok, text)."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    args = [CLAUDE, "-p", "--no-session-persistence"]
    if system:
        args += ["--append-system-prompt", system]
    args += ["--tools", ""]
    try:
        result = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                timeout=TIMEOUT_SECONDS, cwd=WORKDIR, env=env)
    except subprocess.TimeoutExpired:
        return False, f"Timed out after {TIMEOUT_SECONDS} seconds."
    except FileNotFoundError:
        return False, f"Claude Code CLI not found at {CLAUDE}."
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or f"Exit code {result.returncode}").strip()
    return True, result.stdout.strip()


# ---------- text reply (Claude Prompt page) ----------

def md_to_html(text):
    """Escape everything first, then turn a small set of Markdown into tags."""
    out, in_list = [], False
    for raw in htmllib.escape(text, quote=False).split("\n"):
        line = raw.rstrip()
        bullet = re.match(r"^\s*[-*]\s+(.*)$", line)
        if bullet:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>" + inline_md(bullet.group(1)) + "</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        out.append(inline_md(line) + "<br>" if line else "")
    if in_list:
        out.append("</ul>")
    return "".join(out).replace("<br></ul>", "</ul>").rstrip("<br>")


def inline_md(s):
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return s


# ---------- Ask Claude in the lab ----------

def build_lab_prompt(body):
    sel = body.get("selection")
    if sel:
        parts = [f"Selected target: {sel['label']}.", f"Target HTML:\n{sel['html']}"]
        if sel.get("context"):
            parts.append(f"The design it sits inside (for reference only):\n{sel['context'][:MAX_CONTEXT_CHARS]}")
    else:
        parts = ["Nothing is selected, so there is no target to replace.",
                 f"Designs on the page: {json.dumps(body.get('designs', [])[:50])}"]
    return "\n\n".join(parts) + f"\n\nRequest: {body['prompt']}"


def clean_html(s):
    s = re.sub(r"<script\b.*?</script\s*>", "", s, flags=re.I | re.S)
    s = re.sub(r"<script\b[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<(iframe|object|embed|link|meta|base|form)\b[^>]*>", "", s, flags=re.I)
    s = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", s, flags=re.I)
    s = re.sub(r"javascript:", "", s, flags=re.I)
    return s


def wrap(inner, w, h):
    return (f'<div style="position:relative;box-sizing:border-box;width:{w}px;height:{h}px;'
            f'overflow:hidden">{inner}</div>')


def parse_reply(text, has_target):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < start:
        return {"action": "none", "message": text.strip()[:600]}
    data = json.loads(t[start:end + 1])
    action = data.get("action")
    if action == "none":
        return {"action": "none", "message": str(data.get("message", ""))[:600]}
    if action == "replace" and has_target and isinstance(data.get("html"), str):
        return {"action": "replace", "html": clean_html(data["html"]).strip()}
    out = []
    for d in (data.get("designs") or [])[:4] if action == "new" else []:
        w, h = d.get("w"), d.get("h")
        if not (isinstance(d.get("html"), str) and isinstance(w, (int, float)) and isinstance(h, (int, float))):
            continue
        w, h = int(w), int(h)
        if 40 <= w <= 1600 and 40 <= h <= 1600:
            out.append({"name": str(d.get("name", "Design"))[:80], "w": w, "h": h,
                        "html": wrap(clean_html(d["html"]), w, h)})
    if not out:
        raise ValueError("Claude's reply had nothing usable.")
    return {"action": "new", "designs": out}


# ---------- model and thinking settings ----------

MODELS = [("claude-opus-5-5", "Opus 5.5"), ("claude-sonnet-5-5", "Sonnet 5.5"), ("claude-fable-5-2", "Fable 5.2"),
          ("claude-haiku-5-5", "Haiku 5.5"), ("claude-fable-5-1", "Fable 5.1"), ("claude-haiku-4-5", "Haiku 4.5"),
          ("claude-sonnet-5", "Sonnet 5"), ("claude-opus-5", "Opus 5"), ("claude-fable-5", "Fable 5"),
          ("claude-opus-4-8", "Opus 4.8"), ("claude-opus-4-7", "Opus 4.7"), ("claude-opus-4-6", "Opus 4.6"),
          ("claude-sonnet-4-6", "Sonnet 4.6")]
EFFORTS = [("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "xHigh"), ("max", "Max")]
MODEL_IDS = {m for m, _ in MODELS}
EFFORT_IDS = {e for e, _ in EFFORTS}
DEFAULTS = {"model": "claude-sonnet-5-5", "effort": "medium"}
SETTINGS = Path(WORKDIR) / "settings.json"


def pick(value, allowed, fallback):
    return value if isinstance(value, str) and value in allowed else fallback


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        data = {}
    return {"model": pick(data.get("model"), MODEL_IDS, DEFAULTS["model"]),
            "effort": pick(data.get("effort"), EFFORT_IDS, DEFAULTS["effort"])}


MIN_COMPACT = 100000   # Claude Code's own minimum


def saved_compact():
    """The auto-compact points chosen in the panel, per model."""
    try:
        data = json.loads(SETTINGS.read_text()).get("compact") or {}
        return {k: v for k, v in data.items() if k in MODEL_IDS and isinstance(v, int) and v >= MIN_COMPACT}
    except (OSError, ValueError, AttributeError):
        return {}


def compact_at(model):
    """The panel's value for this model, else the one set in Claude Code, else 0 (automatic)."""
    if model in saved_compact():
        return saved_compact()[model]
    try:
        own = json.loads((Path.home() / ".claude" / "settings.json").read_text())
        return int(own["modelSettings"][model]["autoCompactWindow"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def settings_request(body):
    cur = load_settings()
    compact = saved_compact()
    if "model" in body:
        if not isinstance(body["model"], str) or body["model"] not in MODEL_IDS:
            return {"ok": False, "error": "Unknown model."}
        cur["model"] = body["model"]
    if "effort" in body:
        if not isinstance(body["effort"], str) or body["effort"] not in EFFORT_IDS:
            return {"ok": False, "error": "Unknown thinking level."}
        cur["effort"] = body["effort"]
    if "compact" in body:
        n = body["compact"]
        if n is None:
            compact.pop(cur["model"], None)
        elif type(n) is int and MIN_COMPACT <= n <= 2000000:
            compact[cur["model"]] = n
        else:
            return {"ok": False, "error": "Auto-compact must be at least 100,000 tokens."}
    if "model" in body or "effort" in body or "compact" in body:
        SETTINGS.write_text(json.dumps({**cur, "compact": compact}, indent=1))
    chosen = {m: compact_at(m) for m, _ in MODELS}
    return {"ok": True, **cur, "compact_at": chosen,
            "models": [{"id": i, "label": l} for i, l in MODELS],
            "efforts": [{"id": i, "label": l} for i, l in EFFORTS]}


# ---------- one conversation per lab file ----------

def load_sessions():
    try:
        data = json.loads(SESSIONS.read_text())
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in data.items():
        if isinstance(v, str):
            out[k] = {"id": v, "tokens": 0, "window": 0}
        elif isinstance(v, dict) and isinstance(v.get("id"), str):
            out[k] = {"id": v["id"], "tokens": int(v.get("tokens") or 0), "window": int(v.get("window") or 0), "cwd": str(v.get("cwd") or "")}
    return out


def save_session(key, sid, tokens=None, window=0):
    data = load_sessions()
    if sid:
        old = data.get(key, {})
        data[key] = {"id": sid, "tokens": old.get("tokens", 0) if tokens is None else tokens,
                     "window": window or old.get("window", 0), "cwd": old.get("cwd", "")}
    else:
        data.pop(key, None)
    SESSIONS.write_text(json.dumps(data, indent=1))


PROJECTS = Path.home() / ".claude" / "projects"


def session_path(sid):
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", sid or ""):
        return ""
    return next((str(p) for p in PROJECTS.glob(f"*/{sid}.jsonl")), "")


def records(chunk):
    for line in chunk.split(b"\n"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            yield d


def session_summary(path):
    """Folder, title, context size and date of one transcript, or None if it is not a conversation.

    The title is the name given with /rename, else the first thing typed."""
    try:
        stat = path.stat()
        with open(path, "rb") as f:
            head = f.read(600000)
            f.seek(max(0, stat.st_size - 600000))
            tail = f.read()
    except OSError:
        return None
    cwd, first, name, tokens = "", "", "", 0
    for d in records(head):
        cwd = cwd or d.get("cwd") or ""
        if d.get("type") == "custom-title":
            name = d.get("customTitle") or name
        if first or d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain") or d.get("isCompactSummary"):
            continue
        c = (d.get("message") or {}).get("content")
        if isinstance(c, list):
            c = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
        c = str(c or "").strip()
        if c and not c.startswith(("<", "Caveat:", "[Request interrupted")):
            first = " ".join(c.split())[:140]
    for d in records(tail):
        cwd = cwd or d.get("cwd") or ""
        if d.get("type") == "custom-title":
            name = d.get("customTitle") or name
        elif d.get("type") == "assistant" and not d.get("isSidechain"):
            u = (d.get("message") or {}).get("usage") or {}
            n = input_tokens(u) + int(u.get("output_tokens") or 0)
            tokens = n or tokens
        elif d.get("type") == "system" and d.get("subtype") == "compact_boundary":
            tokens = 0
    if not cwd or not (name or first):
        return None
    return {"id": path.stem, "title": name or first, "cwd": cwd, "tokens": tokens, "when": int(stat.st_mtime)}


def list_sessions(limit=150):
    files = []
    for p in PROJECTS.glob("*/*.jsonl"):
        if "claude-mem" in p.parent.name or not re.fullmatch(r"[0-9a-fA-F-]{36}", p.stem):
            continue
        try:
            files.append((p.stat().st_mtime, p))
        except OSError:
            pass
    out = []
    for _, p in sorted(files, reverse=True):
        s = session_summary(p)
        if s:
            out.append(s)
            if len(out) >= limit:
                break
    return out


def input_tokens(u):
    return sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def claude_turn(prompt, sid, model, effort, progress=None, cwd=""):
    """One turn, resuming sid if given. Returns (ok, text, session_id, usage).

    usage = {"context": tokens now in the conversation, "job": output tokens, "input": input tokens,
    "window": the model's context limit or 0}. progress(usage) is called while the reply streams;
    until Claude reports the real output count it is estimated from the text length."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    args = [CLAUDE, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--append-system-prompt", LAB_SYSTEM, "--strict-mcp-config", "--tools", "",
            "--model", model, "--effort", effort]
    if sid:
        args += ["--resume", sid]
    if model in saved_compact():
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(saved_compact()[model])
    use = {"context": 0, "job": 0, "input": 0, "window": 0}
    result, compacted, chars, last, timed_out = None, None, 0, 0.0, []
    with tempfile.TemporaryFile("w+") as errors:
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                                    text=True, cwd=cwd or WORKDIR, env=env)
        except FileNotFoundError:
            return False, f"Claude Code CLI or the session's folder was not found.", sid, use
        timer = threading.Timer(TIMEOUT_SECONDS, lambda: (timed_out.append(1), proc.kill()))
        timer.start()
        other = []
        try:
            try:
                proc.stdin.write(prompt)
                proc.stdin.close()
            except BrokenPipeError:
                pass
            for line in proc.stdout:
                try:
                    data = json.loads(line)
                    kind = data.get("type")
                except (ValueError, AttributeError):
                    other.append(line)
                    continue
                if kind == "result":
                    result = data
                elif kind == "system" and data.get("subtype") == "compact_boundary":
                    compacted = int((data.get("compact_metadata") or {}).get("post_tokens") or 0)
                elif kind == "stream_event" and progress:
                    ev = data.get("event") or {}
                    urgent = False
                    if ev.get("type") == "message_start":
                        use["input"] = input_tokens((ev.get("message") or {}).get("usage") or {})
                        urgent = True
                    elif ev.get("type") == "content_block_delta":
                        d = ev.get("delta") or {}
                        chars += len(d.get("text") or d.get("thinking") or "")
                        use["job"] = max(use["job"], chars // 4)
                    elif ev.get("type") == "message_delta":
                        real = int((ev.get("usage") or {}).get("output_tokens") or 0)
                        if real:
                            use["job"], urgent = real, True
                    else:
                        continue
                    if urgent or time.monotonic() - last > 0.15:
                        last = time.monotonic()
                        use["context"] = use["input"] + use["job"]
                        progress(dict(use, estimate=not urgent or ev.get("type") == "message_start"))
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
        if timed_out:
            return False, f"Timed out after {TIMEOUT_SECONDS} seconds.", sid, use
        if result is None:
            errors.seek(0)
            msg = (errors.read() or "".join(other) or f"Exit code {proc.returncode}").strip()[:600]
            return False, msg, sid, use
    ok = proc.returncode == 0 and not result.get("is_error")
    u = result.get("usage") or {}
    use["job"] = int(u.get("output_tokens") or 0)
    use["input"] = use["input"] or input_tokens(u)
    use["context"] = use["input"] + use["job"]
    if compacted is not None:
        use["context"] = compacted   # 0 means unknown until the next reply
    models = result.get("modelUsage") or {}
    for name, m in models.items():
        if name.startswith(model):
            use["window"] = int((m or {}).get("contextWindow") or 0)
    errs = result.get("errors") or []
    text = str(result.get("result") or ("" if ok else "; ".join(map(str, errs)) or "Claude Code failed."))
    return ok, text, result.get("session_id") or sid, use


def lab_request(body, progress=None):
    key = str(body.get("file") or "unknown")
    cur = load_settings()
    model = pick(body.get("model"), MODEL_IDS, cur["model"])
    effort = pick(body.get("effort"), EFFORT_IDS, cur["effort"])
    s = load_sessions().get(key) or {}
    sid = s.get("id")
    prompt = build_lab_prompt(body)
    ok, text, new_sid, use = claude_turn(prompt, sid, model, effort, progress, s.get("cwd", ""))
    restarted = False
    if not ok and sid and "No conversation found" in text:
        save_session(key, None)
        restarted = True
        ok, text, new_sid, use = claude_turn(prompt, None, model, effort, progress)
    if not ok:
        return {"ok": False, "error": text}
    save_session(key, new_sid, use["context"], use["window"])
    usage = {"context_tokens": use["context"], "context_window": use["window"],
             "job_tokens": use["job"], "input_tokens": use["input"]}
    try:
        reply = parse_reply(text, bool(body.get("selection")))
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        return {"ok": False, "error": f"Could not use the reply: {err}", **usage}
    return {"ok": True, "restarted": restarted, **usage, **reply}


def session_request(body):
    key = str(body.get("file") or "unknown")
    s = load_sessions().get(key) or {}
    action = body.get("action")
    if action == "info":
        sid = s.get("id", "")
        return {"ok": True, "id": sid, "path": session_path(sid) if sid else "",
                "context_tokens": s.get("tokens", 0), "context_window": s.get("window", 0)}
    if action == "list":
        return {"ok": True, "sessions": list_sessions(), "current": s.get("id", "")}
    if action == "use":
        path = session_path(str(body.get("id") or ""))
        found = path and session_summary(Path(path))
        if not found:
            return {"ok": False, "error": "That session could not be found."}
        if not os.path.isdir(found["cwd"]):
            return {"ok": False, "error": f"That session's folder no longer exists: {found['cwd']}"}
        data = load_sessions()
        data[key] = {"id": found["id"], "tokens": found["tokens"], "window": 0, "cwd": found["cwd"]}
        SESSIONS.write_text(json.dumps(data, indent=1))
        return {"ok": True}
    if action == "new":
        save_session(key, None)
        return {"ok": True, "message": "New conversation. The next request starts fresh."}
    if action == "compact":
        if not s.get("id"):
            return {"ok": True, "message": "No conversation to compact yet."}
        cur = load_settings()
        ok, text, new_sid, use = claude_turn("/compact", s["id"], cur["model"], cur["effort"], cwd=s.get("cwd", ""))
        if not ok:
            return {"ok": False, "error": text}
        save_session(key, new_sid, use["context"], use["window"])
        return {"ok": True, "message": "Conversation compacted."}
    if action == "terminal":
        if not s.get("id"):
            return {"ok": False, "error": "No conversation yet. Send a request first."}
        cmd = f'cd {shlex.quote(s.get("cwd") or WORKDIR)} && claude --resume {shlex.quote(s["id"])}'
        cmd = cmd.replace("\\", "\\\\").replace('"', '\\"')   # escape for an AppleScript string
        try:
            subprocess.run(["osascript", "-e", f'tell application "Terminal" to do script "{cmd}"',
                            "-e", 'tell application "Terminal" to activate'],
                           check=True, capture_output=True, text=True, timeout=15)
        except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired) as err:
            return {"ok": False, "error": f"Could not open Terminal: {err}"}
        return {"ok": True, "message": "Opened in Terminal."}
    return {"ok": False, "error": "Unknown action."}


# ---------- HTTP ----------

class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "ClaudeBridge"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if self.headers.get("Origin") == "null":
            self.send_header("Access-Control-Allow-Origin", "null")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj), "application/json; charset=utf-8")

    def _stream_lab(self, body):
        """One JSON object per line: progress lines while Claude replies, then the final reply."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if self.headers.get("Origin") == "null":
            self.send_header("Access-Control-Allow-Origin", "null")
        self.end_headers()

        def send(obj):
            try:
                self.wfile.write((json.dumps(obj) + "\n").encode("utf-8"))
                self.wfile.flush()
            except OSError:
                pass   # the page went away; finish the turn so the session is still saved

        send(lab_request(body, lambda use: send({"progress": use})))

    def _page_file(self):
        path = unquote(self.path.split("?", 1)[0])
        rel = DEFAULT_PAGE if path in ("", "/") else path.lstrip("/")
        target = (HERE / rel).resolve()
        if HERE not in target.parents or target.suffix.lower() != ".html" or not target.is_file():
            return None
        return target

    def do_OPTIONS(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS or self.headers.get("Origin") not in ALLOWED_ORIGINS:
            return self._send(403, "Not allowed", "text/plain; charset=utf-8")
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin"))
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bridge-Token")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            return self._send(403, "Host not allowed", "text/plain; charset=utf-8")
        target = self._page_file()
        if target is None:
            return self._send(404, "Not found", "text/plain; charset=utf-8")
        text = target.read_text(encoding="utf-8").replace(TOKEN_PLACEHOLDER, TOKEN)
        self._send(200, text, "text/html; charset=utf-8")

    def do_POST(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            return self._json(403, {"ok": False, "error": "Host not allowed."})
        if self.path not in ("/api/ask", "/api/lab", "/api/session", "/api/settings"):
            return self._json(404, {"ok": False, "error": "Not found."})
        if self.headers.get("Origin") not in ALLOWED_ORIGINS:
            return self._json(403, {"ok": False, "error": "Origin not allowed."})
        if self.headers.get("X-Bridge-Token") != TOKEN:
            return self._json(403, {"ok": False, "error": "Bad token. Reload the page."})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > (MAX_PROMPT_CHARS + MAX_CONTEXT_CHARS) * 4:
            return self._json(413, {"ok": False, "error": "Request too large."})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json(400, {"ok": False, "error": "Body must be JSON."})
        if not isinstance(body, dict):
            return self._json(400, {"ok": False, "error": "Body must be a JSON object."})
        prompt = body.get("prompt")
        if self.path in ("/api/ask", "/api/lab") and (not isinstance(prompt, str) or not prompt.strip()):
            return self._json(400, {"ok": False, "error": "Prompt is empty."})
        if isinstance(prompt, str) and len(prompt) > MAX_PROMPT_CHARS:
            return self._json(413, {"ok": False, "error": "Prompt too large."})
        # Only requests that run Claude take the lock; settings and session lookups never wait behind it.
        needs_lock = self.path in ("/api/ask", "/api/lab") or (self.path == "/api/session" and body.get("action") == "compact")
        if needs_lock and not LOCK.acquire(blocking=False):
            return self._json(429, {"ok": False, "error": "Claude is still answering the previous prompt."})
        try:
            if self.path == "/api/ask":
                ok, text = run_claude(prompt)
                reply = ({"ok": True, "text": text, "html": md_to_html(text)} if ok
                         else {"ok": False, "error": text})
            elif self.path == "/api/settings":
                reply = settings_request(body)
            elif self.path == "/api/session":
                reply = session_request(body)
            else:
                sel = body.get("selection")
                if sel and not (isinstance(sel, dict) and isinstance(sel.get("html"), str)
                                and len(sel["html"]) <= MAX_CONTEXT_CHARS):
                    reply = {"ok": False, "error": "That selection is too big to edit. Select a smaller part."}
                else:
                    return self._stream_lab(body)
        finally:
            if needs_lock:
                LOCK.release()
        self._json(200, reply)


def load_key():
    os.makedirs(WORKDIR, mode=0o700, exist_ok=True)
    path = Path(WORKDIR) / "key.js"
    found = re.search(r'"([\w-]{20,})"', path.read_text()) if path.exists() else None
    key = found.group(1) if found else secrets.token_urlsafe(24)
    if not found:
        path.write_text(f'window.HL_BRIDGE_KEY="{key}";\n')
        path.chmod(0o600)
    return key


def main():
    global TOKEN
    TOKEN = load_key()
    if not (HERE / DEFAULT_PAGE).exists():
        sys.exit(f"Missing page: {HERE / DEFAULT_PAGE}")
    server = http.server.ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Claude bridge on http://127.0.0.1:{PORT}/  (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
