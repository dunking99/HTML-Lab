"""Edit a plain HTML file on this Mac for the HTML Lab extension (served by claude_bridge.py).

The file is split into the exact pieces it is written in, so an edit changes only the piece it
touches and everything else is written back byte for byte. Elements are numbered in the order
their start tags appear; the extension shows a copy carrying those numbers as data-hl-id."""

import copy
import hashlib
import html
import json
import os
import re
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
FIXED = {"html", "head", "body"}
MAX_PAGE_BYTES = 8 * 1024 * 1024
ATTR = re.compile(r"""([^\s"'<>/=]+)(\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
DECLARATION = re.compile(r"""(?:[^;("']|\([^)]*\)|"[^"]*"|'[^']*')+""")

ASK_SYSTEM = (
    "You change one element of an existing web page. Reply with one JSON object and nothing else, "
    'no code fences: {"html":"..."} is the whole replacement for the element, one root element with '
    'the same tag, or {"message":"..."} if you cannot do it or need to ask something. Change only '
    "what was asked and keep every other attribute, class, id, data- attribute and child exactly as "
    "written, because the page's scripts and styles rely on them. Put new styling in the style "
    "attribute. No script tags or event-handler attributes. Do not invent facts or figures."
)


class Problem(Exception):
    pass


class Raw(str):
    """A comment, doctype or unmatched tag: kept as written and never treated as page text."""


class Element:
    def __init__(self, tag, start, number):
        self.tag, self.start, self.number = tag, start, number
        self.kids, self.end, self.closed = [], "", False


class Events(HTMLParser):
    """Where each tag and comment sits in the source. Whatever lies between them is text."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.source, self.found = source, []
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.feed(source)
        self.close()

    def _at(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def _upto(self, start, mark):
        end = self.source.find(mark, start)
        return len(self.source) if end < 0 else end + len(mark)

    def handle_starttag(self, tag, attrs):
        start = self._at()
        self.found.append((start, start + len(self.get_starttag_text()), "open", tag))

    def handle_startendtag(self, tag, attrs):
        start = self._at()
        self.found.append((start, start + len(self.get_starttag_text()), "lone", tag))

    def handle_endtag(self, tag):
        start = self._at()
        if self.source.startswith("</", start):
            self.found.append((start, self._upto(start, ">"), "close", tag))

    def handle_comment(self, data):
        start = self._at()
        self.found.append((start, self._upto(start, "-->" if self.source.startswith("<!--", start) else ">"), "raw", ""))

    def handle_decl(self, decl):
        start = self._at()
        self.found.append((start, self._upto(start, ">"), "raw", ""))

    def handle_pi(self, data):
        self.handle_decl(data)

    def unknown_decl(self, data):
        self.handle_decl(data)


class Page:
    def __init__(self, source):
        self.root = Element("", "", None)
        self.elements = []
        stack, done = [self.root], 0
        for start, end, kind, tag in Events(source).found:
            if start < done:
                continue
            if start > done:
                stack[-1].kids.append(source[done:start])
            piece, done = source[start:end], end
            if kind in ("open", "lone"):
                el = Element(tag, piece, len(self.elements))
                self.elements.append(el)
                stack[-1].kids.append(el)
                if kind == "lone" or tag in VOID:
                    el.closed = True
                else:
                    stack.append(el)
            elif kind == "close":
                depth = next((i for i in range(len(stack) - 1, 0, -1) if stack[i].tag == tag), None)
                if depth is None:
                    stack[-1].kids.append(Raw(piece))
                else:
                    stack[depth].end, stack[depth].closed = piece, True
                    del stack[depth:]
            else:
                stack[-1].kids.append(Raw(piece))
        if done < len(source):
            stack[-1].kids.append(source[done:])

    def write(self, numbered=False):
        out = []

        def walk(el):
            if numbered and el.number is not None:
                cut = 1 + len(el.tag)
                out.append(f'{el.start[:cut]} data-hl-id="{el.number}"{el.start[cut:]}')
            else:
                out.append(el.start)
            for kid in el.kids:
                walk(kid) if isinstance(kid, Element) else out.append(kid)
            out.append(el.end)

        walk(self.root)
        return "".join(out)

    def _find(self, number):
        """The element with this number and its parent, if it is still in the page."""
        stack = [self.root]
        while stack:
            parent = stack.pop()
            for kid in parent.kids:
                if isinstance(kid, Element):
                    if kid.number == number and number is not None:
                        return kid, parent
                    stack.append(kid)
        raise Problem("That part is no longer in the file.")

    def apply(self, op):
        kind = op.get("op")
        el, parent = self._find(op.get("id"))
        if kind == "text":
            self._text(el, op)
        elif kind == "style":
            self._style(el, str(op.get("prop")), str(op.get("value")))
        elif kind in ("remove", "dup", "move", "replace"):
            if el.tag in FIXED:
                raise Problem("The page's outer frame cannot be moved, copied or removed.")
            if not el.closed:
                raise Problem(f"The <{el.tag}> has no closing tag of its own, so it cannot be moved, copied or removed.")
            at = parent.kids.index(el)
            if kind == "remove":
                del parent.kids[at]
            elif kind == "dup":
                twin = copy.deepcopy(el)
                self._unnumber(twin)
                parent.kids.insert(at + 1, twin)
            elif kind == "replace":
                parent.kids[at] = Raw(str(op.get("html")))
            else:
                step = -1 if op.get("dir") == -1 else 1
                other = next((i for i in range(at + step, len(parent.kids) if step > 0 else -1, step)
                              if isinstance(parent.kids[i], Element)), None)
                if other is None or not parent.kids[other].closed:
                    raise Problem("There is nothing to move it past.")
                parent.kids[at], parent.kids[other] = parent.kids[other], parent.kids[at]
        else:
            raise Problem("Unknown edit.")

    def _unnumber(self, el):
        el.number = None
        for kid in el.kids:
            if isinstance(kid, Element):
                self._unnumber(kid)

    def _text(self, el, op):
        if el.tag in ("script", "style"):
            raise Problem("Scripts and style sheets are not edited as text.")
        places = [i for i, kid in enumerate(el.kids) if type(kid) is str and html.unescape(kid).strip()]
        which, old, new = op.get("n"), str(op.get("old")), str(op.get("new"))
        if not isinstance(which, int) or not 0 <= which < len(places):
            raise Problem("That text is not written in the file (a script puts it there).")
        at = places[which]
        if html.unescape(el.kids[at]).replace("\r\n", "\n") != old.replace("\r\n", "\n"):
            raise Problem("That text differs from the file (a script changes it), so it was left alone.")
        if not new.strip():
            raise Problem("Text cannot be left empty. Delete the element instead.")
        el.kids[at] = html.escape(new, quote=False).replace("\xa0", "&nbsp;")

    def _style(self, el, prop, value):
        if not re.fullmatch(r"-{0,2}[a-z][a-z0-9-]*", prop) or ";" in value or "{" in value:
            raise Problem("That style value cannot be used.")
        cut = 1 + len(el.tag)
        found = next((m for m in ATTR.finditer(el.start, cut) if m.group(1).lower() == "style"), None)
        old = html.unescape(found.group(3).strip("\"'")) if found and found.group(3) else ""
        kept = [d.strip() for d in DECLARATION.findall(old) if d.strip() and d.split(":")[0].strip().lower() != prop]
        if value.strip():
            kept.append(f"{prop}: {value.strip()}")
        attr = 'style="%s"' % "; ".join(kept).replace("&", "&amp;").replace('"', "&quot;")
        if found:
            el.start = el.start[:found.start()] + attr + el.start[found.end():]
        else:
            end = len(el.start) - (2 if el.start.endswith("/>") else 1)
            el.start = el.start[:end].rstrip() + " " + attr + el.start[end:]

    def source_of(self, number):
        el, _ = self._find(number)
        whole = Page("")
        whole.root.kids = [el]
        return el, whole.write()


# ---------- requests ----------

def target(path, lab_marker):
    """The file a request may touch: an .html file in the home folder that is not an HTML Lab."""
    file = Path(path).resolve()
    if file.suffix.lower() not in (".html", ".htm") or not file.is_file():
        raise Problem("Only an .html file on this Mac can be edited.")
    if Path.home().resolve() not in file.parents:
        raise Problem("Only files in your home folder can be edited.")
    if file.stat().st_size > MAX_PAGE_BYTES:
        raise Problem("The file is too large to edit.")
    with open(file, encoding="utf-8", newline="") as f:
        source = f.read()
    if lab_marker.search(source) or 'id="hl-file-key"' in source:
        raise Problem("This is an HTML Lab file. Edit it in the lab itself.")
    return file, source


def version(source):
    return hashlib.sha256(source.encode()).hexdigest()


def edited(source, ops):
    page = Page(source)
    for op in ops:
        if not isinstance(op, dict):
            raise Problem("Unknown edit.")
        page.apply(op)
    return page


def opened(source):
    return {"ok": True, "html": Page(source).write(numbered=True), "version": version(source)}


def save(file, source, ops, backups):
    text = edited(source, ops).write()
    folder = backups / f"{file.stem}-{hashlib.sha256(str(file).encode()).hexdigest()[:8]}"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d-%H%M%S") + f"-{time.time_ns() % 1000000:06d}"
    (folder / f"{stamp}.html").write_bytes(source.encode())
    handle, temp = tempfile.mkstemp(dir=file.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(temp, file.stat().st_mode)
        os.replace(temp, file)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return {**opened(text), "backup": str(folder)}


def ask(source, ops, number, prompt, run_claude):
    page = edited(source, ops)
    el, piece = page.source_of(number)
    if el.tag in FIXED | {"script", "style"} or not el.closed:
        raise Problem("Select a smaller part of the page.")
    if len(piece) > 60000:
        raise Problem("That part is too big. Select something smaller inside it.")
    styles = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", source, re.S | re.I))[:40000]
    ok, text = run_claude(f"The page's style sheet, for reference:\n{styles}\n\nThe element:\n{piece}\n\n"
                          f"What to change:\n{prompt}", ASK_SYSTEM)
    if not ok:
        raise Problem(text)
    try:
        reply = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        raise Problem("Claude's reply could not be read. Try again.")
    if not reply.get("html"):
        return {"ok": True, "message": str(reply.get("message") or "No change was made.")}
    new = str(reply["html"]).strip()
    check = Page(new)
    roots = [k for k in check.root.kids if isinstance(k, Element)]
    loose = [k for k in check.root.kids if type(k) is str and k.strip()]
    if len(roots) != 1 or loose or roots[0].tag != el.tag or not roots[0].closed:
        raise Problem("Claude's reply was not a single replacement element. Try again.")
    before = piece.lower().count("<script"), len(re.findall(r"\son[a-z]+\s*=", piece, re.I))
    after = new.lower().count("<script"), len(re.findall(r"\son[a-z]+\s*=", new, re.I))
    if after[0] > before[0] or after[1] > before[1]:
        raise Problem("Claude's reply added a script, so it was refused.")
    return {"ok": True, "html": new}
