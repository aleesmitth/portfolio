// Lets the page open without a connection. Prices aren't kept here: Python saves the ones it uses.
const PAGE = 'page', PYTHON = 'python', VERSION = 'trial'; // build.py fills in both versions

addEventListener('install', () => skipWaiting());
addEventListener('activate', (e) => e.waitUntil((async () => {
  for (const name of await caches.keys()) if (name !== PAGE && name !== PYTHON) await caches.delete(name);
  await clients.claim();
  for (const page of await clients.matchAll()) page.postMessage({ version: VERSION }); // start.js reloads if it's older
})()));

addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.includes('/prices/')) return;
  const python = url.pathname.includes('/pyodide/');
  e.respondWith((async () => {
    const cache = await caches.open(python ? PYTHON : PAGE), saved = () => cache.match(e.request, { ignoreSearch: true });
    if (python) { const own = await saved(); if (own) return own; } // a version never changes
    try {
      // Asks the site every time: browsers may otherwise keep showing a copy up to 10 minutes old
      const fresh = await fetch(e.request, python ? undefined : { cache: 'no-cache' });
      if (fresh.ok) await cache.put(e.request, fresh.clone());
      return fresh;
    } catch (err) {
      const last = await saved();
      if (last) return last;
      throw err;
    }
  })());
});
