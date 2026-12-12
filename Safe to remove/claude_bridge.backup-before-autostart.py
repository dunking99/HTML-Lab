#!/usr/bin/env python3
"""Local bridge for the HTML Lab pages in this folder.

- Binds to 127.0.0.1 only.
- Serves any .html file in this folder (default: HTML Lab Template.html), with a
  random per-run token filled in wherever the page contains __BRIDGE_TOKEN__.
- POST /api/ask   plain text reply (Claude Prompt page).
- POST /api/lab   JSON designs for Ask Claude in the lab.
  Both run the Claude Code CLI in print mode with all tools disabled. The prompt
  goes to the CLI on stdin, never on the command line.
- Requests are refused unless the Host and Origin are this bridge and the token matches.

Run:  python3 claude_bridge.py   then open http://127.0.0.1:8800/
"""
import html as htmllib
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import unquote

HOST = "127.0.0.1"
PORT = 8800
HERE = Path(__file__).resolve().parent
DEFAULT_PAGE = "HTML Lab Template.html"
CLAUDE = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
TIMEOUT_SECONDS = 180
MAX_PROMPT_CHARS = 20000
MAX_CONTEXT_CHARS = 60000
WORKDIR = os.path.expanduser("~/.claude-bridge-workdir")
TOKEN = secrets.token_urlsafe(24)
TOKEN_PLACEHOLDER = "__BRIDGE_TOKEN__"
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
LOCK = threading.Lock()

LAB_SYSTEM = (
    "You design visual HTML for an HTML Lab canvas. Reply with one JSON object and nothing else: "
    "no prose, no code fences. Shape: "
    '{"designs":[{"name":"short name","w":number,"h":number,"html":"..."}]}. '
    "Mode 'new': return 1 to 4 designs. Mode 'change': return exactly one design that replaces the "
    "target, with the same w and h as the target. Each html value is a single root element with "
    "inline styles only, sized to its w and h in px. No script tags, no event-handler attributes, "
    "no external images, fonts or links. Use real copy that fits. Do not invent facts or figures; "
    "use obviously placeholder values if you need data."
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


# ---------- designs for the lab ----------

def build_lab_prompt(body):
    if body["mode"] == "change":
        target = body["target"]
        html_now = target["html"][:MAX_CONTEXT_CHARS]
        context = (f"Mode: change. The target design is named \"{target['name']}\", "
                   f"{target['w']} by {target['h']} px. Its current HTML:\n{html_now}")
    else:
        existing = json.dumps(body["page"]["designs"][:50])
        context = (f"Mode: new. The page is named \"{body['page']['name']}\". "
                   f"Designs already on it (for reference only): {existing}")
    return f"{context}\n\nRequest: {body['prompt']}"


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


def parse_designs(text, mode, target):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Claude's reply had no JSON object.")
    data = json.loads(t[start:end + 1])
    designs = data.get("designs") if isinstance(data, dict) else None
    if not isinstance(designs, list) or not designs:
        raise ValueError("Claude's reply had no designs.")
    out = []
    for d in designs[:4]:
        if not isinstance(d, dict) or not isinstance(d.get("html"), str):
            continue
        w, h = d.get("w"), d.get("h")
        if mode == "change":
            w, h = target["w"], target["h"]
        if not isinstance(w, (int, float)) or not isinstance(h, (int, float)):
            continue
        w, h = int(w), int(h)
        if not (40 <= w <= 1600 and 40 <= h <= 1600):
            continue
        out.append({"name": str(d.get("name", "Design"))[:80], "w": w, "h": h,
                    "html": wrap(clean_html(d["html"]), w, h)})
        if mode == "change":
            break
    if not out:
        raise ValueError("Claude's reply had no usable designs.")
    return out


def lab_designs(body):
    ok, text = run_claude(build_lab_prompt(body), LAB_SYSTEM)
    if not ok:
        return False, text
    try:
        return True, parse_designs(text, body["mode"], body.get("target"))
    except (ValueError, KeyError, TypeError) as err:
        return False, f"Could not use the reply: {err}"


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
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj), "application/json; charset=utf-8")

    def _page_file(self):
        path = unquote(self.path.split("?", 1)[0])
        rel = DEFAULT_PAGE if path in ("", "/") else path.lstrip("/")
        target = (HERE / rel).resolve()
        if HERE not in target.parents or target.suffix.lower() != ".html" or not target.is_file():
            return None
        return target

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
        if self.path not in ("/api/ask", "/api/lab"):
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
        if not isinstance(prompt, str) or not prompt.strip():
            return self._json(400, {"ok": False, "error": "Prompt is empty."})
        if len(prompt) > MAX_PROMPT_CHARS:
            return self._json(413, {"ok": False, "error": "Prompt too large."})
        if not LOCK.acquire(blocking=False):
            return self._json(429, {"ok": False, "error": "Claude is still answering the previous prompt."})
        try:
            if self.path == "/api/ask":
                ok, text = run_claude(prompt)
                reply = ({"ok": True, "text": text, "html": md_to_html(text)} if ok
                         else {"ok": False, "error": text})
            elif body.get("mode") not in ("new", "change"):
                reply = {"ok": False, "error": "Mode must be new or change."}
            elif body["mode"] == "change" and not (isinstance(body.get("target"), dict)
                                                   and isinstance(body["target"].get("html"), str)):
                reply = {"ok": False, "error": "Change mode needs a target design."}
            else:
                ok, result = lab_designs(body)
                reply = {"ok": True, "designs": result} if ok else {"ok": False, "error": result}
        finally:
            LOCK.release()
        self._json(200, reply)


def main():
    os.makedirs(WORKDIR, exist_ok=True)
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
