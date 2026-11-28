"""Local preview: viewer/ at /, rendered tiles (out/) at /data/, with gameadmin's strict CSP so
anything that would break inside the panel breaks here too. POST /api/maps/refresh starts a
render in the background like gameadmin's button does (worlds from the command line).

    python devserver.py [port] [NAME=WORLD_DIR ...]"""
import http.server
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
args = sys.argv[1:]
PORT = int(args.pop(0)) if args and args[0].isdigit() else 8766
WORLDS = args
running = None


class H(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        path = path.split("?", 1)[0].split("#", 1)[0]
        if path.startswith("/data/"):
            base, rel = ROOT / "out", path[len("/data/"):]
        else:
            base, rel = ROOT / "viewer", path.lstrip("/") or "index.html"
        p = (base / rel).resolve()
        return str(p) if p.is_relative_to(base.resolve()) else str(base / "nope")

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):          # like gameadmin: enable the refresh controls
            html = (ROOT / "viewer" / "index.html").read_text(encoding="utf-8").replace(
                '<span id="refreshctl" hidden>', '<span id="refreshctl" data-url="/api/maps/refresh" hidden>')
            body = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self):
        global running
        if self.path != "/api/maps/refresh" or self.headers.get("X-Gameadmin") != "1":
            return self._json(400, {"error": "bad request"})
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 2) or b"{}")
        mode = req.get("mode")
        if mode not in ("changed", "all"):
            return self._json(400, {"error": "mode must be changed or all"})
        if running and running.poll() is None:
            return self._json(409, {"error": "a refresh is already running"})
        cmd = [sys.executable, "-m", "mcmap", str(ROOT / "out"), *WORLDS, "--trigger=manual"] + (["--force"] if mode == "all" else [])
        running = subprocess.Popen(cmd, cwd=ROOT)
        return self._json(200, {"ok": True})

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
