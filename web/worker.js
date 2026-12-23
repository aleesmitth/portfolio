// Runs the tracker's Python inside the browser, away from the page so that it stays responsive.
const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/'; // build.py points this at the site's own copy
let python, glue, pdfReady;
const address = (p) => new URL(p.url, location.href).href;
const say = (status) => postMessage({ status });
const saveFiles = (load) => new Promise((resolve, reject) => python.FS.syncfs(load, (err) => (err ? reject(err) : resolve())));

async function start() {
  say('Loading the tracker… the first time takes a little longer');
  const [{ loadPyodide }, packages] = await Promise.all([import(`${PYODIDE}pyodide.mjs`), fetch('packages.json').then((r) => r.json())]);
  python = await loadPyodide({ indexURL: PYODIDE });
  await python.loadPackage(packages.start.map(address), { messageCallback: () => {} });
  python.unpackArchive(await (await fetch('app.zip', { cache: 'no-cache' })).arrayBuffer(), 'zip', { extractDir: '/app' });
  python.FS.mkdirTree('/app/data');
  python.FS.mount(python.FS.filesystems.IDBFS, {}, '/app/data'); // the browser's own storage, on this device
  await saveFiles(true);
  python.runPython('import sys; sys.path.insert(0, "/app"); import browser');
  glue = python.pyimport('browser');
  // The PDF reader is large and only needed to import one
  pdfReady = async () => {
    say('Loading the PDF reader…');
    await python.loadPackage(['cryptography', 'charset-normalizer', 'pillow', ...packages.pdf.map(address)], { messageCallback: () => {} });
    python.runPython('import sys, types; sys.modules.setdefault("pypdfium2", types.ModuleType("pypdfium2"))'); // it only draws pages
    pdfReady = async () => {};
  };
  say('Looking up prices…');
  await ask('reload', { force: false });
}

async function download(url) {
  try {
    const answer = await fetch(url, { cache: 'no-cache', credentials: 'omit', referrerPolicy: 'no-referrer' });
    glue.provide(url, answer.status, answer.ok ? await answer.text() : '');
  } catch {
    glue.provide(url, 0, '');
  }
}

// Python says which downloads it's missing; they're fetched all together and it's asked again
async function ask(path, body) {
  try {
    for (let round = 0; round < 6; round++) {
      const text = glue.call(path, body ? JSON.stringify(body) : undefined);
      if (!text.startsWith('{"need": ')) return text;
      await Promise.all(JSON.parse(text).need.map(download));
    }
    return JSON.stringify({ error: 'Prices couldn’t be downloaded.' });
  } finally {
    glue.forget();
  }
}

async function answer(path, body) {
  const changes = { '/api/import': false, '/api/remove': false, '/api/refresh': true };
  if (!(path in changes)) {
    const text = await ask(path, body);
    if (path.startsWith('/api/asset')) await saveFiles(false);
    return text;
  }
  if (path === '/api/import' && body.files.some((f) => /\.pdf$/i.test(f.name) || f.data.startsWith('JVBERi'))) await pdfReady();
  const text = path === '/api/refresh' ? '{}' : await ask(path, body);
  await saveFiles(false);
  await ask('reload', { force: changes[path] });
  await saveFiles(false);
  return text;
}

// One request at a time, in order
let queue = start().then(() => saveFiles(false));
queue.then(() => postMessage({ ready: true }), (err) => postMessage({ failed: String(err) }));
onmessage = ({ data: { id, path, body } }) => {
  queue = queue.then(() => answer(path, body)).then((text) => postMessage({ id, text }), (err) => postMessage({ id, text: JSON.stringify({ error: String(err) }) }));
};
