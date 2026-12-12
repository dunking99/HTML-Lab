#!/usr/bin/env python3
"""Copy the top-level boxes of an HTML page into a new file. No AI, no network service.
The page is opened in hidden Chrome; the result is a still copy (scripts removed)."""
import os, re, sys, pathlib, subprocess, tempfile

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'

JS = r"""
<script id="__x">
setTimeout(function () {
  function isBox(e) {
    var c = getComputedStyle(e), r = e.getBoundingClientRect();
    if (r.width < 120 || r.height < 60 || c.display === 'none' || c.visibility === 'hidden') return false;
    var fill = c.backgroundColor !== 'rgba(0, 0, 0, 0)' && c.backgroundColor !== 'transparent';
    var edge = parseFloat(c.borderTopWidth) > 0 && parseFloat(c.borderBottomWidth) > 0;
    return parseFloat(c.borderTopLeftRadius) >= 6 &&
      (fill || edge || c.boxShadow !== 'none' || c.backgroundImage !== 'none');
  }
  function find() {
    var out = [];
    (function walk(e) {
      for (var k of e.children) {
        if (/^(SCRIPT|STYLE|SVG)$/i.test(k.tagName)) continue;
        if (isBox(k)) out.push(k); else walk(k);
      }
    })(document.body);
    return out;
  }
  // Section tabs: the first visible row of 2+ sibling buttons that is not inside a box.
  // Only that one row is clicked; theme and state switches are left alone.
  function tabs() {
    var boxes = find();
    var all = Array.from(document.querySelectorAll('button, [role="tab"]')).filter(function (b) {
      return b.getBoundingClientRect().width > 0 && !b.closest('form') &&
        !boxes.some(function (x) { return x.contains(b); });
    });
    for (var b of all) {
      var row = all.filter(function (o) { return o.parentElement === b.parentElement; });
      if (row.length > 1) return row;
    }
    return [];
  }
  var parts = [], seen = new Set(), total = 0;
  // a still copy of what is showing now: the boxes plus the wrappers their styles depend on
  function grab() {
    var boxes = find();
    var id = boxes.map(function (b) { return b.getAttribute('class') + '|' + b.textContent; }).join('~');
    if (!boxes.length || seen.has(id)) return;
    seen.add(id); total += boxes.length;
    boxes.forEach(function (b) { b.setAttribute('data-x', ''); });
    var copy = document.body.cloneNode(true);
    var live = document.body.querySelectorAll('canvas');
    copy.querySelectorAll('canvas').forEach(function (v, n) {
      try { var i = new Image(); i.src = live[n].toDataURL(); i.className = v.className;
            i.style.cssText = v.style.cssText; i.width = live[n].clientWidth; i.height = live[n].clientHeight; v.replaceWith(i); } catch (x) {}
    });
    boxes.forEach(function (b) { b.removeAttribute('data-x'); });
    (function prune(e) {
      Array.from(e.childNodes).forEach(function (k) {
        if (k.nodeType === 1 && k.hasAttribute('data-x')) return k.removeAttribute('data-x');
        if (k.nodeType === 1 && k.querySelector('[data-x]')) return prune(k);
        k.remove();
      });
    })(copy);
    parts.push(Array.from(copy.childNodes));
  }
  function finish() {
    // shared icons and gradients live outside the boxes: keep them, invisibly
    var shared = Array.from(document.querySelectorAll('symbol, defs, linearGradient, radialGradient, clipPath, mask, filter'))
      .map(function (d) { return d.closest('svg'); })
      .filter(function (v, n, all) { return v && all.indexOf(v) === n &&
        !parts.some(function (p) { return p.some(function (q) { return q.contains && q.contains(v); }); }); });
    document.body.textContent = '';
    parts.forEach(function (p) { p.forEach(function (n) { document.body.appendChild(n); }); });
    shared.forEach(function (v) {
      v.setAttribute('style', 'position:absolute;width:0;height:0;overflow:hidden');
      document.body.appendChild(v);
    });
    document.querySelectorAll('script, #__still, base').forEach(function (s) { s.remove(); });
    document.documentElement.setAttribute('data-extracted', total);
    document.documentElement.setAttribute('data-views', parts.length);
  }
  grab();
  var count = tabs().length;
  (function next(n) {
    if (n >= count) return finish();
    var t = tabs()[n];           // looked up again: the page may have redrawn the row
    if (!t) return finish();
    t.click();
    setTimeout(function () { grab(); next(n + 1); }, 1200);
  })(0);
}, 5000);
</script>
<style id="__still">*,*::before,*::after{transition:none!important;animation-delay:0s!important;animation-duration:0s!important}</style>
"""

def extract(path):
    src = pathlib.Path(path).resolve()
    html = src.read_text(encoding='utf-8', errors='replace')
    if 'hl-file-key' in html:
        raise SystemExit('This is an HTML Lab file. It holds a private key, so it is not copied.')
    i = html.rfind('</body>')
    i = len(html) if i < 0 else i
    page = html[:i] + JS + html[i:]
    page = re.sub(r'(<head[^>]*>)', lambda m: m.group(1) + f'<base href="{src.parent.as_uri()}/">', page, count=1)
    with tempfile.TemporaryDirectory() as tmp:
        probe = pathlib.Path(tmp, 'probe.html')
        probe.write_text(page, encoding='utf-8')
        dom = subprocess.run([CHROME, '--headless=new', '--disable-gpu', f'--user-data-dir={tmp}/profile',
                              '--window-size=1440,12000', '--virtual-time-budget=30000', '--dump-dom',
                              probe.as_uri()], capture_output=True, text=True, timeout=90).stdout
    found = re.search(r'<html[^>]*data-extracted="(\d+)"', dom)
    if not found or found.group(1) == '0':
        raise SystemExit('No boxes found. Nothing was saved.')
    out = src.with_name(src.stem + ' - components.html')
    n = 2
    while out.exists():
        out = src.with_name(f'{src.stem} - components {n}.html'); n += 1
    out.write_text('<!DOCTYPE html>\n' + re.sub(r'^\s*<!DOCTYPE[^>]*>', '', dom, flags=re.I), encoding='utf-8')
    views = re.search(r'data-views="(\d+)"', dom).group(1)
    print(f'{found.group(1)} boxes from {views} view(s) saved to:\n{out}')

if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise SystemExit('Give one or more HTML files.')
    for f in sys.argv[1:]:
        extract(f)
