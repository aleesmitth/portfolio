// The web version: requests the PC version sends to its local server go to Python in a worker.
const worker = new Worker('worker.js', { type: 'module' }), waiting = new Map();
let count = 0, started = false;
const show = (text) => { const main = document.getElementById('main'); if (!started && main) main.innerHTML = '<p class="muted"></p>', main.firstChild.textContent = text; };

worker.onmessage = ({ data }) => {
  if (data.status) show(data.status);
  else if (data.ready) started = true;
  else if (data.failed) { show(`The tracker couldn’t start: ${data.failed}. Check the connection and reload the page.`); started = true; }
  else { started = true; waiting.get(data.id)(JSON.parse(data.text)); waiting.delete(data.id); }
};
worker.onerror = (e) => show(`The tracker couldn’t start: ${e.message || 'this browser may be too old'}.`);

globalThis.tracker = (path, body) => new Promise((resolve) => {
  waiting.set(++count, resolve);
  worker.postMessage({ id: count, path, body });
});
navigator.storage?.persist?.(); // asks the browser not to clear the files when space runs low
navigator.serviceWorker?.register('offline.js').catch(() => {}); // opens without a connection, with the last prices
