"""Throwaway preview server mirroring the gateway's static routing for visual QA.
/ -> index.html ; /static/* -> static files ; /sw.js,/manifest -> files.
No backend APIs (WS will fail to connect, which is expected for a static preview).
"""
import http.server, socketserver, os, sys

ROOT = os.path.join(os.path.dirname(__file__), "..", "app", "server", "static")
ROOT = os.path.abspath(ROOT)

class H(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        p = path.split("?", 1)[0].split("#", 1)[0]
        if p == "/" or p == "/index.html":
            return os.path.join(ROOT, "index.html")
        if p.startswith("/static/"):
            p = p[len("/static/"):]
        else:
            p = p.lstrip("/")
        return os.path.join(ROOT, *p.split("/"))
    def log_message(self, *a):
        pass

port = int(sys.argv[1]) if len(sys.argv) > 1 else 0
with socketserver.TCPServer(("127.0.0.1", port), H) as httpd:
    print("PORT", httpd.server_address[1], flush=True)
    httpd.serve_forever()