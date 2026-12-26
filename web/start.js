// The web version: requests the PC version sends to its local server go to Python in a worker.
const worker = new Worker('worker.js', { type: 'module' }), waiting = new Map();
let count = 0, started = false, broken = '';
// Only the logo shows at first (web.css): what it's doing appears if it takes long, and a failure right away
const show = (text) => { const line = document.querySelector('.loading'); if (!started && line) line.textContent = text; };
const fail = (text) => {
  broken = text;
  show(text);
  document.body.classList.add('failed');
  if (document.body.classList.contains('starting')) return;
  for (const answer of waiting.values()) answer({ error: text });  // it opened with the last figures, so the page says it
  waiting.clear();
};

worker.onmessage = ({ data }) => {
  if (data.status) show(data.status);
  else if (data.ready) started = true;
  else if (data.failed) { fail(`The tracker couldn’t start: ${data.failed}. Check the connection and reload the page.`); worker.onmessage = null; } // it can’t answer anything after that
  else { started = true; document.body.classList.remove('starting'); waiting.get(data.id)(JSON.parse(data.text)); waiting.delete(data.id); }
};
worker.onerror = (e) => fail(`The tracker couldn’t start: ${e.message || 'this browser may be too old'}.`);

globalThis.tracker = (path, body) => new Promise((resolve) => {
  if (broken) { resolve({ error: broken }); return; }
  waiting.set(++count, resolve);
  worker.postMessage({ id: count, path, body });
  if (path === '/api/import') globalThis.caches?.delete('shared'); // tried once: a file that breaks the page isn't tried again
});
navigator.storage?.persist?.(); // asks the browser not to clear the files when space runs low

const VERSION = 'trial'; // build.py fills it in
globalThis.tracker.version = VERSION; // the figures kept from one version aren't shown by another
// Files shared from another app, kept by offline.js until they're sent to Python
globalThis.tracker.shared = async () => {
  const cache = await caches.open('shared');
  return Promise.all((await cache.keys()).map(async (key) => new File([await (await cache.match(key)).blob()], decodeURIComponent(key.url.split('/').pop()))));
};
const offline = navigator.serviceWorker; // opens without a connection, with the last prices
if (offline) {
  // Moves to a new version by itself, once Python has answered (and saved) everything it was asked
  const reload = () => (waiting.size ? setTimeout(reload, 500) : location.reload());
  offline.addEventListener('message', ({ data }) => { if (data.version !== VERSION) reload(); });
  offline.startMessages();
  offline.register('offline.js').then((site) => {
    // A phone keeps the app open in the background for days, so look again when it comes back
    document.addEventListener('visibilitychange', () => { if (!document.hidden) site.update().catch(() => {}); });
  }, () => {});
}
