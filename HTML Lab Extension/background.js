// The only part that talks to the bridge. The file is taken from the tab's own address,
// so nothing a page does can point an edit at a different file.
const BRIDGE = 'http://127.0.0.1:8800/api/page/';

chrome.action.onClicked.addListener(async (tab) => {
  const allowed = await chrome.extension.isAllowedFileSchemeAccess();
  if (!allowed) return chrome.tabs.create({ url: 'chrome://extensions/?id=' + chrome.runtime.id });
  if (!/^file:.*\.html?([?#]|$)/i.test(tab.url || '')) return;
  chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['editor.js'] });
});

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  const url = sender.url && new URL(sender.url);
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 || !url || url.protocol !== 'file:') return;
  if (!['open', 'check', 'save', 'ask'].includes(message.type)) return;
  const awake = setInterval(() => chrome.runtime.getPlatformInfo(), 20000);
  fetch(BRIDGE + message.type, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...message.body, path: decodeURIComponent(url.pathname) })
  })
    .then((r) => r.text())
    .then((text) => respond(JSON.parse(text)))
    .catch(() => respond({ ok: false, error: 'The Claude bridge did not answer.' }))
    .finally(() => clearInterval(awake));
  return true;
});
