"""Loopback-only static viewer. Replay files are explicitly selected, not arbitrary paths."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import urlsplit


def viewer_server(port: int, ws_port: int | None = None, artifact: dict | None = None):
    assets = files("hexfare").joinpath("web")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/config.json":
                content = json.dumps(
                    {
                        "websocket": f"ws://127.0.0.1:{ws_port}" if ws_port else None,
                        "replay": artifact is not None,
                    }
                ).encode()
                mime = "application/json"
            elif path == "/artifact.json" and artifact is not None:
                # The viewer does not need the potentially large ingress tape.
                content = json.dumps({k: v for k, v in artifact.items() if k != "tape"}).encode()
                mime = "application/json"
            elif path in {"/", "/index.html", "/app.js", "/style.css"}:
                name = "index.html" if path == "/" else path[1:]
                content = assets.joinpath(name).read_bytes()
                mime = {"html": "text/html", "js": "text/javascript", "css": "text/css"}[
                    name.rsplit(".", 1)[1]
                ]
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_):
            pass

    class LocalHTTPServer(ThreadingHTTPServer):
        def server_bind(self):
            # HTTPServer performs a reverse DNS lookup even for loopback. A local
            # inspector must start without depending on the host's DNS resolver.
            TCPServer.server_bind(self)
            self.server_name = "127.0.0.1"
            self.server_port = self.server_address[1]

    server = LocalHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def serve_replay(path: Path, port: int):
    artifact = json.loads(path.read_text())
    if artifact.get("schema_version") != 1 or not artifact.get("frames"):
        raise ValueError("not a supported replay with viewer frames")
    server = viewer_server(port, artifact=artifact)
    print(f"Replay inspector: http://127.0.0.1:{port} (Ctrl-C to stop)", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
