"""Local web app: drop IEB PDFs, get a spreadsheet. Nothing leaves this computer."""

import json
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from convert import convert

HOST, PORT = "127.0.0.1", 8765
URL = f"http://{HOST}:{PORT}"
PAGE = Path(__file__).with_name("index.html")
MAX_BYTES = 200 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            self._send(200, "text/html; charset=utf-8", PAGE.read_bytes())
        else:
            self._send(404, "text/plain", b"Not found")

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if self.path != "/convert" or not 0 < size <= MAX_BYTES:
            self._send(400, "text/plain", b"Bad request")
            return
        try:
            result = convert(json.loads(self.rfile.read(size))["files"])
            self._send(200, "application/json", json.dumps(result).encode())
        except Exception as err:
            traceback.print_exc()
            self._send(500, "application/json", json.dumps({"error": str(err)}).encode())

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows, reuse would let two copies share the port


if __name__ == "__main__":
    open_browser = "--no-browser" not in sys.argv
    try:
        server = Server((HOST, PORT), Handler)
    except OSError:
        print(f"Port {PORT} is busy: the converter is probably already open at {URL}")
        if open_browser:
            webbrowser.open(URL)
        sys.exit(1)
    print(f"IEB converter running at {URL}\nClose this window to stop it.")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [URL]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
