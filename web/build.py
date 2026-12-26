"""Puts the web version together from the same files the PC version uses.

    python web/build.py FOLDER            for trying it out: Python comes from its public servers
    python web/build.py FOLDER --own      with its own copy of Python, for publishing

Prices are added apart, by prices.py."""

import argparse
import hashlib
import json
import shutil
import urllib.request
import zipfile
from pathlib import Path

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
PYTHON = ["app.py", "history.py", "importers.py", "market.py", "moments.py", "portfolio.py", "assets.json",
          "ieb-converter/convert.py", "ieb-converter/ieb_parser.py", "ieb-converter/workbook.py"]
CORE = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"]


def download(url, path, sha256=None):
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"{url} isn't the file expected.")
    path.write_bytes(data)


def own_python(out, packages):
    """Everything from this site, so that no other server can change what runs on the page."""
    folder, base = out / "pyodide", f"https://cdn.jsdelivr.net/pyodide/v{packages['pyodide']}/full/"
    folder.mkdir()
    for name in CORE:
        download(base + name, folder / name, packages["core"][name])
    lock, wanted, done = json.loads((folder / "pyodide-lock.json").read_text(encoding="utf-8"))["packages"], ["cryptography", "charset-normalizer", "pillow"], set()
    while wanted:
        name = wanted.pop()
        if name not in done:
            done.add(name)
            download(base + lock[name]["file_name"], folder / lock[name]["file_name"], lock[name]["sha256"])
            wanted += lock[name]["depends"]
    for group in ("start", "pdf"):
        for p in packages[group]:
            name = p["url"].rsplit("/", 1)[-1]
            download(p["url"], folder / name, p["sha256"])
            p["url"] = f"pyodide/{name}"


def pack(z, path, name):
    """Without the file's date, so that the same code always makes the same app.zip."""
    z.writestr(zipfile.ZipInfo(name), path.read_bytes(), zipfile.ZIP_DEFLATED)


def fill(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def main():
    ask = argparse.ArgumentParser()
    ask.add_argument("folder", type=Path)
    ask.add_argument("--own", action="store_true")
    args = ask.parse_args()
    out = args.folder
    out.mkdir(parents=True, exist_ok=True)
    for name in ("app.js", "charts.js", "touch.js", "style.css", "geist-500.woff2", "geist-license.txt"):
        shutil.copy(ROOT / "static" / name, out / name)
    page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    script = '<script type="module" src="app.js"></script>'
    assert page.count(script) == page.count("<body>") == 1
    title, style = "<title>Portfolio tracker</title>", '<link rel="stylesheet" href="style.css">'
    assert page.count(title) == page.count(style) == 1
    app = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))
    policy = "default-src 'self'; connect-src 'self' https://data912.com https://api.argentinadatos.com; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
    head = (f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n' if args.own else "") + (
        '<meta name="robots" content="noindex">\n<link rel="manifest" href="manifest.json">\n<link rel="apple-touch-icon" href="icon-peak-180.png">\n'
        f'<meta name="theme-color" content="{app["theme_color"]}">')
    page = page.replace("<body>", '<body class="starting">').replace(title, f"<title>{app['name']}</title>\n{head}").replace(style, f'{style}\n<link rel="stylesheet" href="web.css">').replace(script, f'<script type="module" src="start.js"></script>\n{script}')
    (out / "index.html").write_text(page, encoding="utf-8", newline="\n")
    with zipfile.ZipFile(out / "app.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in PYTHON:
            pack(z, ROOT / name, name)
        pack(z, WEB / "browser.py", "browser.py")
    packages, worker = json.loads((WEB / "packages.json").read_text(encoding="utf-8")), (WEB / "worker.js").read_text(encoding="utf-8")
    if args.own:
        own_python(out, packages)
        lines = worker.split("\n")
        at = next(i for i, line in enumerate(lines) if line.startswith("const PYODIDE = "))
        lines[at] = "const PYODIDE = new URL('pyodide/', location.href).href;"
        worker = "\n".join(lines)
    (out / "packages.json").write_text(json.dumps(packages), encoding="utf-8")
    (out / "worker.js").write_text(worker, encoding="utf-8", newline="\n")
    for name in ("start.js", "offline.js", "web.css", "manifest.json", "icon-peak-180.png", "icon-peak-192.png", "icon-peak-512.png",
                 "icon-peak-round-192.png", "icon-peak-round-512.png"):
        shutil.copy(WEB / name, out / name)
    fill(out / "offline.js", "'python'", f"'python-{packages['pyodide']}'")
    # The page moves to a new version when this changes. Prices don't count.
    version = hashlib.sha256(b"".join(p.name.encode() + p.read_bytes() for p in sorted(out.iterdir()) if p.is_file())).hexdigest()[:12]
    for name in ("start.js", "offline.js"):
        fill(out / name, "VERSION = 'trial'", f"VERSION = '{version}'")


if __name__ == "__main__":
    main()
