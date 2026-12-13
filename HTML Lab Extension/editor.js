// Runs when the toolbar button is pressed. The page is shown again from its source file, with each
// element numbered, so what a script changes on screen never reaches the file.
(() => {
  if (window.__htmlLabEditor) return window.__htmlLabEditor.toggle();

  const STYLES = [
    ['color', 'Text colour'], ['background', 'Background'], ['font-size', 'Text size'],
    ['font-weight', 'Weight'], ['text-align', 'Align'], ['width', 'Width'], ['padding', 'Padding'],
    ['margin', 'Margin'], ['gap', 'Gap'], ['border', 'Border'], ['border-radius', 'Corners']
  ];
  const host = document.createElement('div');
  const root = host.attachShadow({ mode: 'open' });
  root.innerHTML = `
  <style>
    :host { all: initial; position: fixed; inset: 0; z-index: 2147483647; font: 13px/1.4 system-ui, sans-serif; color: #1b1b22; }
    /* The page fills the window at its own size; the panel lies on top and never resizes it. */
    .stage { position: absolute; inset: 0; overflow: hidden; visibility: hidden; }
    .stage.ready { visibility: visible; }
    iframe { display: block; border: 0; width: 100%; height: 100%; background: #fff; }
    .box { position: absolute; pointer-events: none; outline: 1px dashed #6b65e0; display: none; }
    .box.sel { outline: 2px solid #3b35c4; }
    aside { position: absolute; top: 0; right: 0; bottom: 0; box-sizing: border-box; width: 300px; overflow-y: auto;
      padding: 12px; background: #fff; border-left: 1px solid #dcdce3; box-shadow: -8px 0 28px rgba(20, 18, 60, .16);
      transform: translateX(110%); visibility: hidden; transition: transform .24s ease, visibility .24s; }
    aside.open { transform: none; visibility: visible; }
    .tab { position: absolute; right: 0; top: 50%; border-radius: 8px 0 0 8px; padding: 10px 8px; writing-mode: vertical-rl;
      box-shadow: -4px 0 14px rgba(20, 18, 60, .18); }
    .tab[hidden] { display: none; }
    @media (prefers-reduced-motion: reduce) { aside { transition: none; } }
    header { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 12px; padding-bottom: 12px;
      border-bottom: 1px solid #dcdce3; }
    header b { flex: 1; }
    .status { flex-basis: 100%; overflow-wrap: anywhere; color: #55555f; }
    .status.bad { color: #a3190f; }
    .break { flex-basis: 100%; }
    button, input, textarea { font: inherit; color: inherit; border: 1px solid #c6c6d0; border-radius: 6px;
      background: #fff; padding: 5px 10px; }
    button { cursor: pointer; }
    button:disabled { opacity: .45; cursor: default; }
    button:focus-visible, input:focus-visible, textarea:focus-visible { outline: 2px solid #3b35c4; outline-offset: 1px; }
    button.main, button[aria-pressed="true"] { background: #2f2a9e; border-color: #2f2a9e; color: #fff; }
    h2 { font-size: 13px; margin: 0 0 8px; word-break: break-all; }
    .row { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
    label { display: grid; grid-template-columns: 84px 1fr; align-items: center; margin-bottom: 6px; }
    label input { min-width: 0; }
    textarea { box-sizing: border-box; width: 100%; min-height: 84px; resize: vertical; margin-bottom: 6px; }
    .hint { color: #55555f; }
  </style>
  <div class="stage"><iframe title="The page being edited"></iframe><div class="box hov"></div><div class="box sel"></div></div>
  <button class="tab" data-do="show" hidden>HTML Lab</button>
  <aside aria-label="HTML Lab">
    <header>
      <b>HTML Lab</b>
      <button data-do="hide" title="Hide this panel to see the whole page">Hide</button>
      <button data-do="close">Close</button>
      <span class="break"></span>
      <button data-do="edit" aria-pressed="true">Edit</button>
      <button data-do="use" aria-pressed="false" title="Click the page as usual, to reach tabs and menus">Use page</button>
      <button data-do="undo" disabled>Undo</button>
      <button data-do="save" class="main" disabled>Save</button>
      <span class="status" role="status">Opening the file…</span>
    </header>
    <p class="hint empty">Click something to select it. Double-click text to change it.</p>
    <div class="panel" hidden>
      <h2></h2>
      <div class="row">
        <button data-do="parent">Select parent</button><button data-do="up">Move earlier</button>
        <button data-do="down">Move later</button><button data-do="dup">Duplicate</button><button data-do="remove">Delete</button>
      </div>
      <div class="styles"></div>
      <h2>Ask Claude about this</h2>
      <textarea aria-label="What should change" placeholder="What should change?"></textarea>
      <button data-do="ask" class="main">Ask Claude</button>
    </div>
  </aside>`;

  const $ = (s) => root.querySelector(s);
  const frame = $('iframe'), panel = $('.panel'), status = $('.status'), prompt = $('textarea');
  let doc, version, ops = [], undo = [], selected = null, hovered = null, mode = 'edit', busy = false, typing = null;

  const say = (text, bad) => { status.textContent = text; status.title = text; status.classList.toggle('bad', !!bad); };
  const send = (type, body) => chrome.runtime.sendMessage({ type, body })
    .catch(() => ({ ok: false, error: 'The extension was reloaded. Refresh the page.' }))
    .then((r) => r || { ok: false, error: 'No reply from the extension.' });
  const numbered = (el) => el && el.closest ? el.closest('[data-hl-id]') : null;
  const id = (el) => Number(el.getAttribute('data-hl-id'));
  const fixed = (el) => ['HTML', 'HEAD', 'BODY'].includes(el.tagName);

  function buttons() {
    $('[data-do=undo]').disabled = busy || !undo.length;
    $('[data-do=save]').disabled = busy || !ops.length;
    $('[data-do=ask]').disabled = busy;
  }

  // One edit at a time: the bridge confirms it fits the file before the page shows it.
  async function change(op, show) {
    if (busy) return false;
    busy = true; buttons();
    const reply = await send('check', { version, ops: ops.concat(op) });
    busy = false;
    if (reply.ok) { ops.push(op); say(ops.length + ' unsaved'); undo.push(show()); }
    else say(reply.error, true);
    buttons();
    return reply.ok;
  }

  function select(el) {
    selected = el;
    panel.hidden = !el;
    $('.empty').hidden = !!el;
    if (!el) return;
    panel.querySelector('h2').textContent = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
      (typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).join('.') : '');
    const computed = doc.defaultView.getComputedStyle(el);
    for (const input of root.querySelectorAll('.styles input')) {
      input.value = el.style.getPropertyValue(input.name);
      input.placeholder = computed.getPropertyValue(input.name);
    }
  }

  function setStyle(prop, value) {
    const el = selected;
    if (!el) return;
    if (value && !CSS.supports(prop, value)) return say('“' + value + '” is not a valid ' + prop + '.', true);
    change({ op: 'style', id: id(el), prop, value }, () => {
      const before = el.getAttribute('style');
      if (value) el.style.setProperty(prop, value); else el.style.removeProperty(prop);
      return () => before === null ? el.removeAttribute('style') : el.setAttribute('style', before);
    });
  }

  function sibling(el, step) {
    let other = el;
    do other = step < 0 ? other.previousElementSibling : other.nextElementSibling;
    while (other && !other.hasAttribute('data-hl-id'));
    return other;
  }

  function structure(kind) {
    const el = selected;
    if (!el || fixed(el)) return say('Select something inside the page first.', true);
    if (kind === 'remove') {
      return change({ op: 'remove', id: id(el) }, () => {
        const mark = doc.createComment(''); el.replaceWith(mark); select(null);
        return () => mark.replaceWith(el);
      });
    }
    if (kind === 'dup') {
      return change({ op: 'dup', id: id(el) }, () => {
        const twin = el.cloneNode(true);
        for (const node of [twin, ...twin.querySelectorAll('[data-hl-id]')]) node.removeAttribute('data-hl-id');
        el.after(twin);
        say('Save before editing the copy.');
        return () => twin.remove();
      });
    }
    const step = kind === 'up' ? -1 : 1, other = sibling(el, step);
    if (!other) return say('There is nothing to move it past.', true);
    change({ op: 'move', id: id(el), dir: step }, () => {
      const a = doc.createComment(''), b = doc.createComment('');
      el.replaceWith(a); other.replaceWith(b); a.replaceWith(other); b.replaceWith(el);
      return () => {
        const c = doc.createComment(''), d = doc.createComment('');
        el.replaceWith(c); other.replaceWith(d); c.replaceWith(other); d.replaceWith(el);
      };
    });
  }

  async function ask() {
    const el = selected, text = prompt.value.trim();
    if (!el || !text || busy) return;
    busy = true; buttons(); say('Claude is working…');
    const reply = await send('ask', { version, ops, id: id(el), prompt: text });
    busy = false; buttons();
    if (!reply.ok) return say(reply.error, true);
    if (!reply.html) return say(reply.message);
    const done = await change({ op: 'replace', id: id(el), html: reply.html }, () => {
      const holder = doc.createElement('template'); holder.innerHTML = reply.html;
      const next = holder.content.firstElementChild;
      el.replaceWith(next); select(null);
      return () => next.replaceWith(el);
    });
    if (done) { prompt.value = ''; say('Changed. Check it, then Save or Undo.'); }
  }

  // Double-click text: the one run of text under the pointer becomes editable.
  function editText(event) {
    const at = doc.caretRangeFromPoint(event.clientX, event.clientY), node = at && at.startContainer;
    if (!node || node.nodeType !== 3 || !node.nodeValue.trim() || busy) return;
    const parent = node.parentElement;
    if (!parent.hasAttribute('data-hl-id')) return say('That text is made by a script, so ask Claude to change the script.', true);
    const n = [...parent.childNodes].filter((c) => c.nodeType === 3 && c.nodeValue.trim()).indexOf(node);
    const old = node.nodeValue, span = doc.createElement('span');
    node.replaceWith(span); span.append(node);
    span.contentEditable = 'plaintext-only'; span.focus();
    doc.getSelection().selectAllChildren(span);
    typing = async (keep) => {
      typing = null;
      const value = span.textContent, fresh = doc.createTextNode(old);
      span.replaceWith(fresh);
      if (!keep || value === old) return;
      await change({ op: 'text', id: id(parent), n, old, new: value }, () => {
        fresh.nodeValue = value;
        return () => { fresh.nodeValue = old; };
      });
    };
    span.addEventListener('blur', () => typing && typing(true));
    span.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); typing(true); }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); typing(false); }
    });
  }

  function keys(event) {
    const command = event.metaKey || event.ctrlKey, key = event.key.toLowerCase();
    const inField = typing || event.composedPath()[0].matches?.('input, textarea, [contenteditable]');
    if (command && key === 's') { event.preventDefault(); if (typing) typing(true); else run.save(); }
    else if (inField) return;
    else if (command && key === 'z') { event.preventDefault(); run.undo(); }
    else if (key === 'escape') select(null);
    else if (key === 'backspace' && mode === 'edit' && selected) { event.preventDefault(); structure('remove'); }
  }

  function wire() {
    doc = frame.contentDocument;
    const editing = (e) => mode === 'edit' && !(typing && e.target.isContentEditable);
    for (const type of ['click', 'dblclick', 'mousedown', 'mouseup', 'pointerdown', 'pointerup', 'submit', 'change']) {
      doc.addEventListener(type, (e) => {
        if (!editing(e)) {
          // An in-page link would load the whole file inside the editor, so scroll instead.
          const link = type === 'click' && mode === 'use' && e.target.closest('a[href]');
          if (link) {
            e.preventDefault();
            const hash = link.getAttribute('href');
            if (hash.startsWith('#')) doc.getElementById(hash.slice(1))?.scrollIntoView();
            else say('Links are off while editing. Close the editor to follow them.');
          }
          return;
        }
        e.stopImmediatePropagation();
        if (type === 'click' || type === 'submit') e.preventDefault();
        if (type === 'click') { if (typing) typing(true); select(numbered(e.target)); }
        if (type === 'dblclick') { e.preventDefault(); editText(e); }
      }, true);
    }
    doc.addEventListener('mouseover', (e) => { hovered = numbered(e.target); }, true);
    doc.addEventListener('keydown', keys, true);
  }

  async function load(scroll) {
    const reply = await send('open');
    if (!reply.ok) return say(reply.error, true);
    version = reply.version; ops = []; undo = []; select(null); buttons();
    $('.stage').classList.remove('ready');   // the page underneath stays in view until the copy has loaded
    await new Promise((done) => {
      frame.onload = done;
      frame.srcdoc = reply.html;
    });
    wire();
    frame.contentWindow.scrollTo({ top: scroll || 0, behavior: 'instant' });
    $('.stage').classList.add('ready');
    say(decodeURIComponent(location.pathname.split('/').pop()));
    return true;
  }

  const run = {
    edit: () => setMode('edit'),
    use: () => setMode('use'),
    undo: () => {
      if (busy || !undo.length) return;
      ops.pop(); undo.pop()(); select(null); buttons();
      say(ops.length ? ops.length + ' unsaved' : 'No unsaved changes');
    },
    save: async () => {
      if (busy || !ops.length) return;
      busy = true; buttons(); say('Saving…');
      const scroll = frame.contentWindow.scrollY;
      const reply = await send('save', { version, ops });
      busy = false;
      if (!reply.ok) { buttons(); return say(reply.error, true); }
      if (await load(scroll)) say('Saved. The earlier version is backed up.');
    },
    close: () => {
      if (ops.length && !confirm('Close without saving your changes?')) return;
      ops = [];
      const top = frame.contentWindow.scrollY;
      drawer(false);
      $('.tab').hidden = true;
      setTimeout(() => {
        host.remove();
        document.documentElement.style.overflow = overflow;
        // The page underneath still shows the file as it was before any save.
        if (version !== first) location.reload();
        else window.scrollTo({ top, behavior: 'instant' });
      }, 240);
    },
    hide: () => { drawer(false); $('.tab').hidden = false; },
    show: () => { drawer(true); $('.tab').hidden = true; },
    parent: () => selected && select(numbered(selected.parentElement) || selected),
    up: () => structure('up'), down: () => structure('down'),
    dup: () => structure('dup'), remove: () => structure('remove'),
    ask
  };

  function drawer(open) { $('aside').classList.toggle('open', open); }

  function setMode(next) {
    if (typing) typing(true);
    mode = next; hovered = null; select(null);
    for (const m of ['edit', 'use']) $(`[data-do=${m}]`).setAttribute('aria-pressed', m === next);
  }

  for (const [prop, name] of STYLES) {
    const label = document.createElement('label'), input = document.createElement('input');
    input.name = prop;
    input.addEventListener('change', () => setStyle(prop, input.value.trim()));
    label.append(name, input);
    $('.styles').append(label);
  }
  root.addEventListener('click', (e) => e.isTrusted && run[e.target.dataset?.do]?.());
  root.addEventListener('keydown', (e) => { keys(e); e.stopPropagation(); });
  addEventListener('beforeunload', (e) => { if (host.isConnected && ops.length) e.preventDefault(); });

  (function outline() {
    for (const [box, el] of [[$('.box.sel'), selected], [$('.box.hov'), mode === 'edit' ? hovered : null]]) {
      const r = el && el.isConnected && el.getBoundingClientRect();
      box.style.display = r ? 'block' : 'none';
      if (r) Object.assign(box.style, { left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px' });
    }
    requestAnimationFrame(outline);
  })();

  let first, overflow;
  async function start() {
    overflow = document.documentElement.style.overflow;
    const top = window.scrollY;
    // Without this the hidden page keeps its scrollbar, and the copy would be narrower than the window.
    document.documentElement.style.overflow = 'hidden';
    document.documentElement.append(host);
    $('.tab').hidden = true;
    requestAnimationFrame(() => requestAnimationFrame(() => drawer(true)));
    if (await load(top)) first = version;
  }
  window.__htmlLabEditor = { toggle: () => host.isConnected ? run.close() : start() };
  start();
})();
