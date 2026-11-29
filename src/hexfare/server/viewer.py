"""Loopback-only static viewer. Replay files are explicitly selected, not arbitrary paths."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import parse_qs, urlsplit


def viewer_server(
    port: int,
    ws_port: int | None = None,
    artifact: dict | None = None,
    study: Path | None = None,
    metrics_provider=None,
):
    assets = files("hexfare").joinpath("web")
    report, runs = None, {}
    if study is not None:
        report_path = study / "report.json"
        if report_path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("study report too large")
        report = json.loads(report_path.read_text())
        if report.get("experiment") != "paired_research_lab":
            raise ValueError("unsupported study report")
        for run in report["runs"]:
            if run["status"] == "complete":
                path = (study / run["path"]).resolve()
                if not path.is_relative_to(study.resolve()):
                    raise ValueError("study run path escapes selected directory")
                runs[run["id"]] = (path, run)
        if not runs:
            raise ValueError("study has no completed runs to inspect")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            if path == "/metrics" and metrics_provider is not None:
                content = metrics_provider().encode()
                mime = "text/plain; version=0.0.4"
            elif path == "/config.json":
                content = json.dumps(
                    {
                        "websocket": f"ws://127.0.0.1:{ws_port}" if ws_port else None,
                        "replay": artifact is not None or report is not None,
                        "study": report is not None,
                        "runs": [
                            {
                                "id": identity,
                                "label": (
                                    f"{run['arm']} · seed {run['seed']} · window {run['window']}"
                                ),
                            }
                            for identity, (_, run) in runs.items()
                        ],
                    }
                ).encode()
                mime = "application/json"
            elif path == "/report.json" and report is not None:
                content = json.dumps(report).encode()
                mime = "application/json"
            elif path == "/artifact.json" and (artifact is not None or report is not None):
                selected = artifact
                if report is not None:
                    from hexfare.sim.runs import load_run

                    identity = parse_qs(url.query).get("run", [next(iter(runs))])[0]
                    if identity not in runs:
                        self.send_error(404)
                        return
                    try:
                        _, selected = load_run(runs[identity][0], viewer=True)
                    except (ValueError, OSError):
                        self.send_error(422, "run evidence failed validation")
                        return
                # The viewer does not need the potentially large ingress tape.
                content = json.dumps(
                    {
                        k: v
                        for k, v in selected.items()
                        if k not in {"tape", "demand", "final_state"}
                    }
                ).encode()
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
    if path.is_dir() and (path / "report.json").exists():
        server = viewer_server(port, study=path)
    else:
        if path.is_dir() or path.name == "manifest.json":
            from hexfare.sim.runs import load_run

            _, artifact = load_run(path, viewer=True)
        else:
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
