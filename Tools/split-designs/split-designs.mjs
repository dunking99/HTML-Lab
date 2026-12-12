#!/usr/bin/env node
// split-designs: give it one HTML file, get one copy-ready fragment per design (box/card).
// Usage: node split-designs.mjs "<file.html>" [--out "<folder>"] [--wait 700]
// It renders the file in headless Chrome, walks every tab/page/frame, finds the cards,
// names each one from its nearest caption or heading, and writes:
//   <out>/designs/NNN name.html   one fragment per box, styles inlined, paste-ready
//   <out>/index.html              all boxes on one page for browsing
//   <out>/manifest.json           name, page, frame, size and file for every box
import {spawn} from 'node:child_process'; import fs from 'node:fs'; import path from 'node:path';
import {pathToFileURL} from 'node:url';

const args = process.argv.slice(2);
const flag = (n, d) => { const i = args.indexOf(n); return i >= 0 ? args[i + 1] : d; };
const file = args.find((a, i) => !a.startsWith('--') && (i === 0 || !args[i - 1].startsWith('--')));
if (!file) { console.error('usage: node split-designs.mjs "<file.html>" [--out "<folder>"] [--wait 700]'); process.exit(1); }
const abs = path.resolve(file);
const stem = path.basename(abs).replace(/\.html?$/i, '');
const outDir = path.resolve(flag('--out', path.join(path.dirname(abs), stem + ' designs')));
const WAIT = Number(flag('--wait', 700));
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ---------- code that runs inside each page/frame ----------
const BOOT = String.raw`
(function(){
  if (window.__sd) return;
  const SVG = 'http://www.w3.org/2000/svg';
  const INH = new Set(('color font font-family font-size font-style font-weight font-variant font-variant-numeric font-feature-settings ' +
    'font-stretch font-kerning font-synthesis line-height letter-spacing word-spacing text-align text-indent text-transform text-shadow ' +
    'white-space word-break overflow-wrap direction writing-mode visibility cursor list-style quotes caret-color fill fill-opacity fill-rule ' +
    'stroke stroke-width stroke-opacity stroke-linecap stroke-linejoin stroke-miterlimit stroke-dasharray stroke-dashoffset paint-order ' +
    'text-rendering tab-size hyphens -webkit-font-smoothing -webkit-text-stroke-color clip-rule').split(' '));
  const S = window.__sd = { seen: new WeakSet(), ref: null };
  const vis = el => el.checkVisibility ? el.checkVisibility() : el.getClientRects().length > 0;
  const shown = el => el.checkVisibility ? el.checkVisibility({visibilityProperty: true}) : true;
  const txt = s => (s || '').replace(/\s+/g, ' ').trim();

  // A card: big enough, rounded, and filled, shadowed or outlined.
  function isCard(el) {
    const r = el.getBoundingClientRect();
    if (r.width < 140 || r.height < 70) return false;
    const cs = getComputedStyle(el);
    if (parseFloat(cs.borderTopLeftRadius) < 8) return false;
    const bg = (cs.backgroundColor !== 'rgba(0, 0, 0, 0)' && cs.backgroundColor !== 'transparent') || (cs.backgroundImage && cs.backgroundImage !== 'none');
    const sh = cs.boxShadow && cs.boxShadow !== 'none';
    const bd = parseFloat(cs.borderTopWidth) > 0 && cs.borderTopStyle !== 'none';
    return !!(bg || sh || bd);
  }

  // Name: nearest caption or heading before the card, walking up at most 5 levels.
  function nameOf(b) {
    const namers = scope => [...scope.querySelectorAll('figcaption,h1,h2,h3,h4,h5,h6')].filter(x => !b.contains(x) && !x.contains(b));
    const textOf = x => {
      if (x.tagName === 'FIGCAPTION') { const sp = [...x.children].filter(c => txt(c.textContent)); if (sp.length) return txt(sp[sp.length - 1].textContent); }
      return txt(x.textContent);
    };
    // A heading or caption inside the box is its own name.
    const own = b.querySelector('figcaption,h1,h2,h3,h4,h5,h6');
    if (own) return textOf(own);
    let node = b.parentElement;
    for (let d = 0; d < 5 && node && node !== document.body; d++, node = node.parentElement) {
      const found = namers(node);
      const before = found.filter(x => x.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      const pick = before.length ? before[before.length - 1] : found[0];
      if (pick) return textOf(pick);
    }
    node = b.parentElement;
    for (let d = 0; d < 3 && node && node !== document.body; d++, node = node.parentElement) {
      const leaves = [...node.querySelectorAll('*')].filter(x => !b.contains(x) && !x.contains(b) && !x.querySelector('svg,canvas') &&
        (x.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) && txt(x.textContent).length >= 2 && txt(x.textContent).length <= 60 && x.children.length <= 3);
      if (leaves.length) return txt(leaves[leaves.length - 1].textContent);
    }
    const heads = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')].filter(x => x.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    if (heads.length) return txt(heads[heads.length - 1].textContent);
    const lab = b.getAttribute('aria-label') || (b.querySelector('[aria-label]') || {}).getAttribute?.('aria-label');
    return txt(lab);
  }

  function refs() {
    if (S.ref) return S.ref;
    const f = document.createElement('iframe');
    f.style.cssText = 'position:absolute;left:-9999px;top:0;width:200px;height:200px;visibility:hidden';
    document.body.appendChild(f);
    const rd = f.contentDocument;
    const snap = cs => { const o = {}; for (let i = 0; i < cs.length; i++) o[cs[i]] = cs.getPropertyValue(cs[i]); return o; };
    S.ref = { frame: f, map: {}, body: snap(getComputedStyle(rd.body)), rd };
    return S.ref;
  }
  function refFor(el) {
    const R = refs();
    const ns = el.namespaceURI === SVG ? 'svg' : 'html';
    const key = ns + ':' + el.localName;
    if (!R.map[key]) {
      let host = R.rd.body, made;
      if (ns === 'svg') { const s = R.rd.createElementNS(SVG, 'svg'); R.rd.body.appendChild(s); host = s; made = R.rd.createElementNS(SVG, el.localName); }
      else made = R.rd.createElement(el.localName);
      host.appendChild(made);
      const cs = getComputedStyle(made), o = {};
      for (let i = 0; i < cs.length; i++) o[cs[i]] = cs.getPropertyValue(cs[i]);
      R.map[key] = o;
      (ns === 'svg' ? host.parentNode : host).removeChild(ns === 'svg' ? host : made);
    }
    return R.map[key];
  }

  // Copy of the card with every computed style that differs from a plain element written inline.
  function fragment(b) {
    const clone = b.cloneNode(true);
    const src = [b, ...b.querySelectorAll('*')];
    const dst = [clone, ...clone.querySelectorAll('*')];
    const csOf = new Map();
    for (let i = 0; i < src.length; i++) {
      const s = src[i], d = dst[i];
      const cs = getComputedStyle(s);
      csOf.set(s, cs);
      const pcs = s === b ? null : csOf.get(s.parentElement);
      const ref = refFor(s), body = refs().body, parts = [];
      for (let k = 0; k < cs.length; k++) {
        const p = cs[k];
        if (/^(transition|animation)/.test(p)) continue;
        const v = p === 'visibility' ? 'visible' : cs.getPropertyValue(p);
        const base = INH.has(p) ? (pcs ? pcs.getPropertyValue(p) : body[p]) : ref[p];
        if (v !== base) parts.push(p + ':' + v);
      }
      d.setAttribute('style', parts.join(';'));
    }
    // Carry over any SVG symbols, gradients or patterns the card points at, so the copy still draws.
    let html = clone.outerHTML, defs = '';
    const ids = new Set([...html.matchAll(/(?:href="#|url\(["']?#)([^"')\s]+)/g)].map(m => m[1]));
    for (const id of ids) {
      if (clone.querySelector('[id="' + id + '"]')) continue;
      const el = document.getElementById(id);
      if (el) defs += el.outerHTML;
    }
    if (defs) html = '<svg width="0" height="0" style="position:absolute" aria-hidden="true">' + defs + '</svg>' + html;
    return html;
  }

  // Cards in this page that are on screen now and have not been recorded yet.
  window.__sdCollect = function (label) {
    const all = [...document.body.querySelectorAll('*')].filter(el => vis(el) && isCard(el));
    const C = new Set(all);
    const boxes = [];
    for (const el of all) {
      let a = el.parentElement, inside = false;
      while (a) { if (boxes.includes(a)) { inside = true; break; } a = a.parentElement; }
      if (inside) continue;
      // Count cards directly inside this one. Two or more means it is a grid or page, not a box.
      let direct = 0;
      for (const d of el.querySelectorAll('*')) {
        if (!C.has(d)) continue;
        let p = d.parentElement, nearest = null;
        while (p && p !== el) { if (C.has(p)) { nearest = p; break; } p = p.parentElement; }
        if (!nearest) direct++;
      }
      const names = el.querySelectorAll('h1,h2,h3,h4,h5,h6,figcaption').length;
      if (direct >= 2 && names >= 2) continue;
      boxes.push(el);
    }
    const out = [];
    for (const b of boxes) {
      if (S.seen.has(b)) continue;
      S.seen.add(b);
      const r = b.getBoundingClientRect();
      out.push({ name: nameOf(b), state: label, w: Math.round(r.width), h: Math.round(r.height), html: fragment(b) });
    }
    return out;
  };
  // Tab and page buttons on this page.
  const SEL = 'nav button,[role=tab],nb-tab,[data-go],[data-nb-go],[role=tablist] button';
  window.__sdControls = function () {
    const out = [], keys = new Set();
    document.querySelectorAll(SEL).forEach((el, i) => {
      if (!vis(el)) return;
      const t = txt(el.textContent).slice(0, 60);
      if (!t || keys.has(t)) return;
      keys.add(t); out.push({ i, label: t });
    });
    return out;
  };
  window.__sdClick = function (i) { const el = document.querySelectorAll(SEL)[i]; if (el) el.click(); return !!el; };
})();`;

// ---------- Chrome driver ----------
// Frames come in two kinds. Most are in the page's own process and show up in the frame tree.
// Sandboxed frames run in their own process and only show up as separate "iframe" targets, so
// the splitter attaches to those too, after each tab click, in case a click brings one in.
const port = 9400 + Math.floor(Math.random() * 500);
const prof = fs.mkdtempSync(path.join(process.env.TMPDIR || '/tmp', 'split-'));
const chrome = spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${prof}`, '--window-size=1600,1000', '--disable-gpu', 'about:blank'], {stdio: 'ignore'});
const openSocket = (wsUrl, onEvent) => new Promise(async resolve => {
  const sock = new WebSocket(wsUrl);
  await new Promise(r => sock.onopen = r);
  const pend = {}; let n = 0;
  sock.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend[m.id]) { pend[m.id](m); delete pend[m.id]; }
    if (onEvent) onEvent(m);
  };
  const send = (method, params = {}) => new Promise(r => { const id = ++n; pend[id] = r; sock.send(JSON.stringify({id, method, params})); });
  resolve({send, close: () => { try { sock.close(); } catch {} }});
});
let tabs;
for (let i = 0; i < 80; i++) { await sleep(250); try { tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); if (tabs.find(t => t.type === 'page')) break; } catch {} }
const ctxByFrame = new Map();
const top = await openSocket(tabs.find(t => t.type === 'page').webSocketDebuggerUrl, m => {
  if (m.method === 'Runtime.executionContextCreated') {
    const c = m.params.context;
    if (c.auxData && c.auxData.isDefault && c.auxData.frameId) ctxByFrame.set(c.auxData.frameId, c.id); // latest wins: the page replaces its blank context on load
  }
});
await top.send('Runtime.enable'); await top.send('Page.enable'); await top.send('DOM.enable');
await top.send('Page.navigate', {url: pathToFileURL(abs).href});
await sleep(4000);
const evalTop = async expr => { const r = await top.send('Runtime.evaluate', {expression: expr, returnByValue: true, awaitPromise: true}); return r.result && r.result.result ? r.result.result.value : null; };
const evalCtx = async (ctxId, expr) => { const r = await top.send('Runtime.evaluate', {expression: expr, contextId: ctxId, returnByValue: true, awaitPromise: true}); return r.result && r.result.result ? r.result.result.value : null; };

// Every document we read: the page itself, its in-process frames, and sandboxed frame targets.
const docs = new Map();     // key -> {key, label, ev(expr), booted}
docs.set('top', {key: 'top', label: '', ev: expr => evalTop(expr), booted: false});
async function addInProcess(node, parentLabel) {
  let label = '';
  try {
    const owner = await top.send('DOM.getFrameOwner', {frameId: node.frame.id});
    const desc = await top.send('DOM.describeNode', {backendNodeId: owner.result.backendNodeId});
    const attrs = desc.result.node.attributes || [];
    const get = k => { const i = attrs.indexOf(k); return i >= 0 ? attrs[i + 1] : ''; };
    label = get('title') || get('id') || get('name') || '';
  } catch {}
  const ctxId = ctxByFrame.get(node.frame.id);
  if (ctxId) docs.set(node.frame.id, {key: node.frame.id, label, ev: expr => evalCtx(ctxId, expr), booted: false});
  for (const c of node.childFrames || []) await addInProcess(c, label);
}
const {result: {frameTree}} = await top.send('Page.getFrameTree');
for (const c of frameTree.childFrames || []) await addInProcess(c, '');

const seenTargets = new Set();
let oopCount = 0;
async function syncTargets() {
  let list = [];
  try { list = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); } catch {}
  const fresh = [];
  for (const t of list) {
    if (t.type !== 'iframe' || seenTargets.has(t.id)) continue;
    seenTargets.add(t.id);
    const conn = await openSocket(t.webSocketDebuggerUrl);
    await conn.send('Runtime.enable');
    oopCount++;
    const doc = {key: t.id, label: `frame ${oopCount}`, booted: false,
      ev: async expr => { const r = await conn.send('Runtime.evaluate', {expression: expr, returnByValue: true, awaitPromise: true}); return r.result && r.result.result ? r.result.result.value : null; }};
    docs.set(t.id, doc);
    fresh.push(doc);
    if (process.env.SPLIT_DEBUG) console.error('attached', t.id.slice(0,6), doc.label);
  }
  for (const d of fresh) { await sleep(1200); const r = await d.ev(BOOT); d.booted = true; if (process.env.SPLIT_DEBUG) console.error('boot', d.label, JSON.stringify(r), await d.ev('typeof window.__sdCollect + " " + (document.body ? document.body.querySelectorAll("*").length : -1)') , await d.ev('(()=>{try{return String(window.__sdCollect("x").length)}catch(e){return "ERR "+e.message+" "+(e.stack||"").slice(0,300)}})()')); }
}
async function bootAll() { for (const d of docs.values()) if (!d.booted) { await d.ev(BOOT); d.booted = true; } }

// Each document: which cards it shows right now, and its own tab buttons.
const found = [];
async function collect(d, state) {
  const list = await d.ev(`window.__sdCollect(${JSON.stringify(state)})`) || [];
  if (process.env.SPLIT_DEBUG) console.error('collect', d.key.slice(0,6), d.label, JSON.stringify(state), list.length);
  for (const b of list) found.push({...b, frame: d.label, frameKey: d.key});
}
async function walkDoc(d, state, levels) {
  await collect(d, state);
  if (levels <= 0) return;
  const ctrls = await d.ev('window.__sdControls()') || [];
  for (const c of ctrls) {
    await d.ev(`window.__sdClick(${c.i})`);
    await sleep(WAIT);
    await walkDoc(d, state ? state + ' › ' + c.label : c.label, levels - 1);
  }
}
// Walk the page's own tabs. For each tab state, collect the page and every frame in that state.
async function walkPage(state, levels) {
  await bootAll();
  await collect(docs.get('top'), state);
  for (const d of docs.values()) if (d.key !== 'top') await walkDoc(d, state, 1);
  if (levels <= 0) return;
  const ctrls = await docs.get('top').ev('window.__sdControls()') || [];
  for (const c of ctrls) {
    await docs.get('top').ev(`window.__sdClick(${c.i})`);
    await sleep(WAIT);
    await syncTargets();
    await walkPage(state ? state + ' › ' + c.label : c.label, levels - 1);
  }
}
await syncTargets();
await sleep(1500);
await walkPage('', 1);
await syncTargets();
for (const d of docs.values()) if (d.key !== 'top') await walkDoc(d, '', 1);

const cleanup = async () => { for (const d of docs.values()) if (d.close) d.close(); top.close(); chrome.kill(); await sleep(300); fs.rmSync(prof, {recursive: true, force: true}); };

// Name each box, drop a shared leading phrase (like "matrix at top, ") when most names have it.
const withComma = found.filter(b => b.name.includes(', '));
const counts = {};
for (const b of withComma) { const p = b.name.split(', ')[0]; counts[p] = (counts[p] || 0) + 1; }
const topPrefix = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
if (topPrefix && topPrefix[1] >= found.length / 2) {
  for (const b of found) if (b.name.startsWith(topPrefix[0] + ', ')) b.name = b.name.slice(topPrefix[0].length + 2);
}
const frameLabel = key => { const d = docs.get(key); return d ? d.label : ''; };

// Write the output.
const designs = path.join(outDir, 'designs');
fs.mkdirSync(designs, {recursive: true});
const slug = s => (s || 'unnamed').replace(/[\/\\:*?"<>|]/g, '').replace(/\s+/g, ' ').trim().slice(0, 70) || 'unnamed';
const manifest = [];
found.forEach((b, i) => {
  const n = String(i + 1).padStart(3, '0');
  const fileName = `${n} ${slug(b.name)}.html`;
  fs.writeFileSync(path.join(designs, fileName), b.html + '\n');
  manifest.push({n: i + 1, name: b.name || '(unnamed)', page: b.state || '', frame: frameLabel(b.frameKey), width: b.w, height: b.h, file: 'designs/' + fileName});
});
fs.writeFileSync(path.join(outDir, 'manifest.json'), JSON.stringify(manifest, null, 2));
const cards = manifest.map(m => `<figure style="margin:0 0 28px"><figcaption style="font:600 13px -apple-system,sans-serif;margin:0 0 8px">${m.n}. ${m.name.replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]))}</figcaption>${fs.readFileSync(path.join(outDir, m.file), 'utf8')}</figure>`).join('\n');
fs.writeFileSync(path.join(outDir, 'index.html'), `<!doctype html><meta charset="utf-8"><title>${stem} · designs</title><body style="font-family:-apple-system,sans-serif;padding:24px;background:#f4f4f6">${cards}</body>`);

const distinct = new Set(manifest.map(m => m.name)).size;
console.log(`${stem}: ${manifest.length} boxes, ${distinct} distinct names`);
const byPage = {};
for (const m of manifest) { const k = (m.frame ? m.frame + ' · ' : '') + (m.page || '(top)'); byPage[k] = (byPage[k] || 0) + 1; }
for (const [k, v] of Object.entries(byPage)) console.log(`  ${String(v).padStart(3)}  ${k}`);
console.log(`Output: ${outDir}`);
await cleanup();
process.exit(0);
