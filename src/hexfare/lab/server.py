"""Loopback-only, same-origin application API and packaged no-build browser shell."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from socketserver import TCPServer
from urllib.parse import parse_qs, unquote, urlsplit

from hexfare.lab.service import Lab


def server(
    workspace="artifacts/lab",
    port=8788,
    open_paths=(),
    *,
    sessions_provider=None,
    metrics_provider=None,
):
    lab = Lab(workspace)
    if sessions_provider is not None:
        lab._sessions = sessions_provider
    try:
        for path in open_paths:
            imported = lab.import_path(path)
            if not getattr(lab, "initial_run_id", None):
                lab.initial_run_id = imported["run_id"]
    except Exception:
        lab.close()
        raise
    assets = files("hexfare").joinpath("web")

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, value, mime="application/json", filename=None):
            content = (
                value if isinstance(value, bytes) else json.dumps(value, allow_nan=False).encode()
            )
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(content)

        def check_host(self):
            return self.headers.get("Host") in {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }

        def do_GET(self):
            if not self.check_host():
                self.respond(
                    403,
                    {
                        "error": {
                            "code": "invalid_host",
                            "message": "Use the loopback application URL",
                        }
                    },
                )
                return
            try:
                url = urlsplit(self.path)
                path = unquote(url.path)
                query = {key: values[0] for key, values in parse_qs(url.query).items()}
                if path == "/metrics" and metrics_provider is not None:
                    self.respond(200, metrics_provider().encode(), "text/plain; version=0.0.4")
                elif path.startswith("/api/v1/"):
                    parts = path[len("/api/v1/") :].strip("/").split("/")
                    resource = parts[0]
                    if resource == "bootstrap":
                        result = lab.bootstrap()
                    elif resource == "health":
                        result = {"status": "ready", "active_job": lab.active_job}
                    elif resource == "runs":
                        if len(parts) == 1:
                            result = {
                                "runs": lab.list_runs(
                                    query.get("search", ""), query.get("archived") == "true"
                                )
                            }
                        elif len(parts) == 2:
                            result = {"run": lab.get_run(parts[1])}
                        elif parts[2] == "requests":
                            result = lab.requests(parts[1], **query)
                        elif parts[2] == "events":
                            result = lab.events(parts[1], **query)
                        elif parts[2] == "state":
                            result = lab.state(parts[1], query.get("event", 0))
                        elif parts[2] == "frames":
                            result = lab.frames(parts[1])
                        elif parts[2] == "export":
                            self.respond(
                                200,
                                lab.export(parts[1]),
                                "application/zip",
                                f"hexfare-{parts[1]}.zip",
                            )
                            return
                        else:
                            raise KeyError(path)
                    elif resource == "jobs":
                        result = (
                            {"jobs": lab.jobs()}
                            if len(parts) == 1
                            else {"job": lab.get_job(parts[1])}
                        )
                    elif resource == "compare":
                        result = lab.compare(query["left"], query["right"])
                    elif resource == "assets":
                        result = {
                            "assets": [
                                r
                                for r in lab.list_runs()
                                if r.get("kind") in {"dataset", "roads", "calibration"}
                            ]
                        }
                    elif resource == "sessions":
                        if len(parts) == 1:
                            result = {"sessions": lab.sessions.list()}
                        elif len(parts) == 2:
                            result = {"session": lab.sessions.get(parts[1])}
                        elif parts[2] in {"requests", "events", "frames"}:
                            result = getattr(lab.sessions, parts[2])(parts[1], **query)
                        elif parts[2] == "export":
                            content = json.dumps(
                                lab.sessions.diagnostics(parts[1]), allow_nan=False
                            ).encode()
                            self.respond(
                                200, content, "application/json", f"hexfare-session-{parts[1]}.json"
                            )
                            return
                        else:
                            raise KeyError(path)
                    else:
                        raise KeyError(path)
                    self.respond(200, result)
                else:
                    name = "index.html" if path == "/" else path.lstrip("/")
                    if not re.fullmatch(
                        r"[A-Za-z0-9_/-]+\.(?:html|js|css)", name
                    ) or ".." in name.split("/"):
                        raise KeyError(path)
                    file = assets.joinpath(name)
                    if not file.is_file():
                        raise KeyError(path)
                    mime = {
                        "html": "text/html; charset=utf-8",
                        "js": "text/javascript; charset=utf-8",
                        "css": "text/css; charset=utf-8",
                    }[name.rsplit(".", 1)[1]]
                    self.respond(200, file.read_bytes(), mime)
            except (KeyError, StopIteration, FileNotFoundError):
                self.respond(404, {"error": {"code": "not_found", "message": "Resource not found"}})
            except (ValueError, TypeError, OSError) as exc:
                self.respond(422, {"error": {"code": "invalid_evidence", "message": str(exc)}})
            except RuntimeError as exc:
                self.respond(503, {"error": {"code": "unavailable", "message": str(exc)}})

        def do_POST(self):
            origin = self.headers.get("Origin")
            expected = {
                f"http://127.0.0.1:{self.server.server_port}",
                f"http://localhost:{self.server.server_port}",
            }
            if (
                not self.check_host()
                or (origin is not None and origin not in expected)
                or self.headers.get("X-Hexfare-Token") != lab.token
            ):
                self.respond(
                    403,
                    {
                        "error": {
                            "code": "forbidden",
                            "message": "A local application session is required",
                        }
                    },
                )
                return
            if self.headers.get_content_type() != "application/json":
                self.respond(
                    415, {"error": {"code": "json_required", "message": "Use application/json"}}
                )
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 96 * 1024 * 1024:
                    raise ValueError("request exceeds the 96 MiB upload budget")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("request must be a JSON object")
                if any(key.endswith(("_path", "_paths")) for key in body):
                    raise ValueError("Use registered resource IDs or upload a file")
                path = urlsplit(self.path).path
                parts = path.removeprefix("/api/v1/").strip("/").split("/")

                def execute():
                    if path == "/api/v1/runs":
                        return lab.create_run(body)
                    if path == "/api/v1/imports":
                        return lab.import_upload(body)
                    if path == "/api/v1/studies":
                        return lab.create_study(body)
                    if path == "/api/v1/preparations":
                        return lab.prepare(body)
                    if path == "/api/v1/sessions":
                        return {"session": lab.sessions.start(body)}
                    if len(parts) == 3 and parts[0] == "runs":
                        return lab.action(parts[1], parts[2], body)
                    if len(parts) == 3 and parts[0] == "jobs":
                        return lab.job_action(parts[1], parts[2])
                    if len(parts) == 3 and parts[0] == "sessions":
                        return {"session": lab.sessions.action(parts[1], parts[2], body)}
                    raise KeyError(path)

                result = lab.operation(body.get("operation_id"), path, body, execute)
                self.respond(200, result)
            except (KeyError, StopIteration, FileNotFoundError):
                self.respond(404, {"error": {"code": "not_found", "message": "Resource not found"}})
            except (ValueError, TypeError, OSError) as exc:
                self.respond(422, {"error": {"code": "invalid_request", "message": str(exc)}})
            except RuntimeError as exc:
                self.respond(503, {"error": {"code": "unavailable", "message": str(exc)}})

        def log_message(self, *_):
            pass

    class ApplicationServer(ThreadingHTTPServer):
        daemon_threads = True

        def server_bind(self):
            TCPServer.server_bind(self)
            self.server_name = "127.0.0.1"
            self.server_port = self.server_address[1]

        def server_close(self):
            super().server_close()
            lab.close()

    try:
        http = ApplicationServer(("127.0.0.1", port), Handler)
    except Exception:
        lab.close()
        raise
    http.lab = lab
    threading.Thread(target=http.serve_forever, name="hexfare-lab-http", daemon=True).start()
    return http


def run(workspace="artifacts/lab", port=8788, open_paths=()):
    http = server(workspace, port, open_paths)
    print(f"Hexfare workspace: http://127.0.0.1:{http.server_port} (Ctrl-C to stop)", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        http.shutdown()
        http.server_close()
