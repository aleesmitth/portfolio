// Lets the page open without a connection. Prices aren't kept here: Python saves the ones it uses.
const PAGE = 'page', PYTHON = 'python', VERSION = 'trial'; // build.py fills in both versions
const SHARED = 'shared'; // files shared from another app, until the page imports them

addEventListener('install', () => skipWaiting());
addEventListener('activate', (e) => e.waitUntil((async () => {
  for (const name of await caches.keys()) if (![PAGE, PYTHON, SHARED].includes(name)) await caches.delete(name);
  await clients.claim();
  for (const page of await clients.matchAll()) page.postMessage({ version: VERSION }); // start.js reloads if it's older
})()));

// Android's Share button sends the files here (manifest.json). They don't leave the device: there's no server
async function receive(request) {
  const cache = await caches.open(SHARED), files = (await request.formData()).getAll('files').filter((f) => f.name);
  await Promise.all(files.map((f) => cache.put(`shared/${encodeURIComponent(f.name)}`, new Response(f))));
  return Response.redirect('./#data', 303);
}

addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method === 'POST' && url.href === new URL('share', location).href) { e.respondWith(receive(e.request)); return; }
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
