"""Local preview: viewer/ at /, rendered tiles (out/) at /data/, with gameadmin's strict CSP so
anything that would break inside the panel breaks here too.   python devserver.py [port]"""
import http.server
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'"


class H(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        path = path.split("?", 1)[0].split("#", 1)[0]
        if path.startswith("/data/"):
            base, rel = ROOT / "out", path[len("/data/"):]
        else:
            base, rel = ROOT / "viewer", path.lstrip("/") or "index.html"
        p = (base / rel).resolve()
        return str(p) if p.is_relative_to(base.resolve()) else str(base / "nope")

    def end_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a):
        pass


port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
