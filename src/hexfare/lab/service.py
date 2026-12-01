"""Persistent application catalog and one supervised computation queue."""

import base64
import hashlib
import importlib.util
import json
import os
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from hexfare.lab.evidence import (
    MAX_IMPORT,
    Evidence,
    export_archive,
    query_index,
    read_json,
)
from hexfare.lab.worker import PRESETS, compile_recipe, source_receipt
from hexfare.provenance import provenance
from hexfare.sim.trace import canonical
from hexfare.storage import write_json

TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}


class Lab:
    def __init__(self, workspace="artifacts/lab"):
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        for directory in ("runs", "jobs", "imports", "sessions"):
            (self.workspace / directory).mkdir(exist_ok=True)
        self._workspace_lock = (self.workspace / ".application.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self._workspace_lock.seek(0)
                self._workspace_lock.write(b"0")
                self._workspace_lock.flush()
                self._workspace_lock.seek(0)
                msvcrt.locking(self._workspace_lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._workspace_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._workspace_lock.close()
            raise ValueError(
                "This workspace is already open in another Hexfare application"
            ) from exc
        self.closed = False
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.workspace / "catalog.sqlite3", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS operations
                (id TEXT PRIMARY KEY, fingerprint TEXT, result TEXT);
        """)
        self.environment = provenance()
        for job in self.jobs():
            if job["status"] in {"queued", "running", "cancelling"}:
                job.update(
                    status="interrupted", error="Application stopped before this attempt completed."
                )
                self._put("jobs", job)
                if job.get("run_id"):
                    run = self.get_run(job["run_id"])
                    if run.get("status") in {"queued", "running"}:
                        self._put("runs", {**run, "status": "interrupted"})
        self.token = secrets.token_urlsafe(32)
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.process = None
        self.active_job = None
        self._sessions = None
        self.queue_thread = threading.Thread(
            target=self._queue, name="hexfare-lab-jobs", daemon=True
        )
        self.queue_thread.start()

    def _put(self, table, value):
        if table not in {"runs", "jobs"}:
            raise ValueError("invalid catalog table")
        with self.lock:
            self.db.execute(
                f"INSERT OR REPLACE INTO {table} VALUES (?,?)",
                (value["id"], json.dumps(value, allow_nan=False)),
            )
            self.db.commit()
        return value

    def _get(self, table, identity):
        with self.lock:
            row = self.db.execute(f"SELECT data FROM {table} WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise KeyError(identity)
        return json.loads(row[0])

    def _all(self, table):
        with self.lock:
            return [json.loads(row[0]) for row in self.db.execute(f"SELECT data FROM {table}")]

    def bootstrap(self):
        return {
            "version": 1,
            "token": self.token,
            "presets": PRESETS,
            "workspace": str(self.workspace),
            "runs": self.list_runs(),
            "jobs": self.jobs(),
            "dependencies": {
                name: importlib.util.find_spec(name) is not None
                for name in ("scipy", "websockets", "matplotlib")
            },
            "sessions": self.sessions.list() if self._sessions is not None else [],
            "initial_session_id": getattr(self._sessions, "initial_id", None),
            "initial_run_id": getattr(self, "initial_run_id", None),
        }

    @property
    def sessions(self):
        if self._sessions is None:
            with self.lock:
                if self._sessions is None:
                    from hexfare.lab.live import Sessions

                    self._sessions = Sessions(self.workspace)
        return self._sessions

    def list_runs(self, search="", archived=False):
        return sorted(
            [
                self._current_capabilities(run)
                for run in self._all("runs")
                if (archived or not run.get("archived"))
                and search.lower() in run.get("title", "").lower()
            ],
            key=lambda run: run["created_at"],
            reverse=True,
        )

    def get_run(self, identity):
        run = self._current_capabilities(self._get("runs", identity))
        spec = run.get("spec", {})
        run["can_edit"] = bool(
            spec.get("preset") in {"baseline", "expired_accept", "stale_session"}
            and "recipe" not in spec
        )
        for field in ("dataset_id", "road_graph_id", "travel_profile_id"):
            if spec.get(field):
                try:
                    self._get("runs", spec[field])
                except KeyError:
                    run["can_edit"] = False
        children = [child for child in self._all("runs") if child.get("parent_id") == identity]
        if children:
            run["children"] = sorted(children, key=lambda child: child["created_at"])
        # Partial studies remain useful while work is running or interrupted.
        study_path = self.workspace / "runs" / identity / "study" / "report.json"
        if study_path.exists():
            run["report"] = read_json(study_path)
            run["summary"] = run["report"]
        return run

    def _current_capabilities(self, run):
        """Refresh derived environment facts without rereading large immutable artifacts."""
        recorded = run.get("compatibility", {}).get("expected")
        if not recorded:
            return run
        current = self.environment
        key = "execution_hash" if "execution_hash" in recorded else "source_hash"
        detail = "Recorded execution environment is compatible."
        compatible = True
        if not recorded.get(key) or recorded[key] != current.get(key):
            compatible, detail = False, "Execution source differs from the recorded execution."
        elif recorded.get("python") != current.get("python") or recorded.get(
            "dependencies", {}
        ).get("h3") != current.get("dependencies", {}).get("h3"):
            compatible, detail = False, "Python/H3 environment differs from the recorded execution."
        config = run.get("summary", {}).get("config", {})
        failure = run.get("failure") or {}
        solver_matches = all(
            recorded.get("dependencies", {}).get(name) == current.get("dependencies", {}).get(name)
            for name in ("scipy", "numpy")
        )
        if (
            compatible
            and config.get("policy") == "batch"
            and failure.get("phase") == "solver"
            and not solver_matches
        ):
            compatible, detail = (
                False,
                "Batch solver environment differs from the recorded execution.",
            )
        run["compatibility"] = {
            "compatible": compatible,
            "detail": detail,
            "expected": recorded,
            "actual": current,
        }
        kind = run.get("kind")
        caps = dict(run.get("capabilities", {}))
        caps["verify"] = compatible and kind in {"run", "legacy", "failure", "control", "study"}
        caps["state"] = compatible and kind in {"run", "legacy", "failure", "control"}
        caps["reduce"] = (
            compatible
            and kind == "failure"
            and caps.get("rerun", False)
            and failure.get("phase") not in {"solver", "capture", "harness", "routing"}
            and failure.get("check_id") != "RoutingBudgetError"
            and (config.get("policy") != "batch" or solver_matches)
        )
        run["capabilities"] = caps
        return run

    def _new_run(self, title, spec=None, parent_id=None, relation=None):
        identity, now = uuid.uuid4().hex, time.time()
        directory = self.workspace / "runs" / identity
        directory.mkdir()
        run = {
            "id": identity,
            "title": str(title or "Untitled run")[:160],
            "kind": "pending",
            "status": "queued",
            "created_at": now,
            "updated_at": now,
            "archived": False,
            "spec": spec or {},
            "parent_id": parent_id,
            "relation": relation,
            "capabilities": {"inspect": False},
            "integrity": {"status": "pending"},
            "verification": {"status": "not_verified"},
            "source": source_receipt(),
        }
        self._put("runs", run)
        write_json(directory / "application.json", {k: v for k, v in run.items() if k != "status"})
        return run

    def _resolve_inputs(self, spec):
        spec = dict(spec)
        if "training_id" in spec and "dataset_id" not in spec:
            spec["dataset_id"] = spec["training_id"]
        if "profile_id" in spec and "travel_profile_id" not in spec:
            spec["travel_profile_id"] = spec["profile_id"]
        if "slowdown" in spec:
            advanced = dict(spec.get("advanced") or {})
            slowdown = spec.pop("slowdown")
            if slowdown is None or slowdown == "":
                advanced.pop("slowdown", None)
            else:
                advanced["slowdown"] = slowdown
            spec["advanced"] = advanced
        for field, target, kind in (
            ("dataset_id", "dataset_path", "dataset"),
            ("road_graph_id", "road_graph_path", "roads"),
            ("travel_profile_id", "travel_profile_path", "calibration"),
        ):
            if field in spec and spec[field] in (None, ""):
                spec.pop(field)
                spec.pop(target, None)
                continue
            if spec.get(field):
                item = self.get_run(spec[field])
                if item.get("kind") != kind or item.get("status") != "ready":
                    raise ValueError(f"choose a completed {kind} input")
                spec[target] = item["artifact_path"]
        if spec.get("dataset_ids"):
            datasets = [self.get_run(identity) for identity in spec["dataset_ids"]]
            if any(
                item.get("kind") != "dataset" or item.get("status") != "ready" for item in datasets
            ):
                raise ValueError("choose completed historical datasets")
            spec["dataset_paths"] = [item["artifact_path"] for item in datasets]
        return spec

    @staticmethod
    def _merge_run_spec(original, changes):
        """Omitted inputs are retained; explicit clears remove their frozen references."""
        original = dict(original)
        cleared = {field for field, value in changes.items() if value is None or value == ""}
        if "dataset_id" in cleared or "dataset_ids" in cleared:
            for field in (
                "dataset_id",
                "dataset_ids",
                "dataset_path",
                "dataset_paths",
                "training_id",
            ):
                original.pop(field, None)
        if "travel_profile_id" in cleared or "profile_id" in cleared:
            for field in ("travel_profile_id", "travel_profile_path", "profile_id"):
                original.pop(field, None)
        if "road_graph_id" in cleared:
            for field in (
                "road_graph_id",
                "road_graph_path",
                "travel_profile_id",
                "travel_profile_path",
                "profile_id",
                "occupied_time",
            ):
                original.pop(field, None)
            advanced = dict(original.get("advanced") or {})
            for field in ("slowdown", "max_snap_m"):
                advanced.pop(field, None)
            original["advanced"] = advanced
        return {**original, **changes}

    def _freeze_inputs(self, spec, directory):
        spec = json.loads(json.dumps(spec))
        for field in ("dataset_path", "road_graph_path", "travel_profile_path"):
            if spec.get(field):
                source = Path(spec[field])
                content = source.read_bytes()
                if len(content) > 64 * 1024 * 1024:
                    raise ValueError("prepared input exceeds 64 MiB")
                target = directory / f"{field}.json"
                target.write_bytes(content)
                spec[field] = str(target)
        if spec.get("dataset_paths"):
            paths = []
            for index, source in enumerate(spec["dataset_paths"]):
                content = Path(source).read_bytes()
                if len(content) > 64 * 1024 * 1024:
                    raise ValueError("prepared input exceeds 64 MiB")
                target = directory / f"dataset-{index}.json"
                target.write_bytes(content)
                paths.append(str(target))
            spec["dataset_paths"] = paths
        return spec

    def create_run(self, spec, parent_id=None):
        spec = dict(spec) if "recipe" in spec else self._resolve_inputs(spec)
        recipe = compile_recipe(spec)
        if (
            recipe.get("config", {}).get("policy") == "batch"
            and importlib.util.find_spec("scipy") is None
        ):
            raise ValueError("Batch matching requires the matching extra: uv sync --extra matching")
        title = spec.get("title") or next(
            (p["title"] for p in PRESETS if p["id"] == spec.get("preset", "baseline")),
            "Recorded run",
        )
        run = self._new_run(title, spec, parent_id, "rerun" if parent_id else None)
        spec = self._freeze_inputs(spec, self.workspace / "runs" / run["id"])
        run["spec"] = spec
        self._put("runs", run)
        write_json(self.workspace / "runs" / run["id"] / "recipe.json", recipe)
        job = self._submit("execute", run["id"], {"recipe": recipe})
        return {"run_id": run["id"], "job_id": job["id"]}

    def create_study(self, spec):
        spec = self._resolve_inputs(spec)
        if spec.get("dataset_path") and not spec.get("dataset_paths"):
            spec["dataset_paths"] = [spec["dataset_path"]]
        seeds, policies = int(spec.get("seeds", 2)), spec.get("policies", ["greedy", "batch"])
        if not 1 <= seeds <= 20 or not policies or not set(policies) <= {"greedy", "batch"}:
            raise ValueError("invalid study seeds or policies")
        if len(set(policies)) != len(policies):
            raise ValueError("matching policies must be distinct")
        if seeds * len(policies) * 2 * len(spec.get("dataset_paths", [None])) > 80:
            raise ValueError("study exceeds 80 arms")
        if "batch" in policies and importlib.util.find_spec("scipy") is None:
            raise ValueError("Batch matching requires the matching extra")
        compile_recipe({**spec, "policy": policies[0]})
        run = self._new_run(spec.get("title", "Paired policy study"), spec)
        spec = self._freeze_inputs(spec, self.workspace / "runs" / run["id"])
        run["spec"] = spec
        run["kind"] = "study"
        self._put("runs", run)
        job = self._submit(
            "study",
            run["id"],
            {"spec": spec, "study_path": str(self.workspace / "runs" / run["id"] / "study")},
        )
        return {"run_id": run["id"], "job_id": job["id"]}

    def import_path(self, path, title=None, parent_id=None, relation=None):
        path = Path(path).resolve()
        if not path.exists() or path.is_symlink():
            raise ValueError("select an existing evidence file or directory")
        run = self._new_run(title or path.name, parent_id=parent_id, relation=relation)
        destination = self.workspace / "imports" / run["id"]
        if path.is_dir():
            files = list(path.rglob("*"))
            if any(file.is_symlink() for file in files):
                raise ValueError("linked evidence is not supported")
            if sum(file.stat().st_size for file in files if file.is_file()) > MAX_IMPORT:
                raise ValueError("evidence exceeds import budget")
            shutil.copytree(path, destination)
        else:
            if path.stat().st_size > MAX_IMPORT:
                raise ValueError("evidence exceeds import budget")
            destination.mkdir()
            shutil.copy2(path, destination / path.name)
            destination = destination / path.name
        job = self._submit("index", run["id"], {"artifact_path": str(destination)})
        return {"run_id": run["id"], "job_id": job["id"]}

    def import_upload(self, spec):
        name = Path(str(spec.get("name", "evidence.json"))).name
        content = base64.b64decode(spec.get("data_base64", ""), validate=True)
        if not content or len(content) > MAX_IMPORT:
            raise ValueError("empty or oversized import")
        run = self._new_run(spec.get("title", name))
        directory = self.workspace / "imports" / run["id"]
        directory.mkdir()
        source = directory / name
        source.write_bytes(content)
        job = self._submit("import", run["id"], {"source_path": str(source)})
        return {"run_id": run["id"], "job_id": job["id"]}

    def prepare(self, spec):
        aliases = {
            "import-tlc": "dataset",
            "import-roads": "roads",
            "fetch-tlc": "fetch_dataset",
            "fetch-roads": "fetch_roads",
            "calibrate-travel": "calibration",
        }
        spec = {**spec, "kind": aliases.get(spec.get("kind"), spec.get("kind", "dataset"))}
        spec = self._resolve_inputs(spec)
        if spec.get("data_base64"):
            content = base64.b64decode(spec["data_base64"], validate=True)
            if len(content) > 64 * 1024 * 1024:
                raise ValueError("preparation input exceeds 64 MiB")
            identity = uuid.uuid4().hex
            path = self.workspace / "imports" / identity
            path.write_bytes(content)
            spec = {k: v for k, v in spec.items() if k != "data_base64"}
            spec["source_path"] = str(path)
        if spec.get("kind", "dataset") in {"dataset", "roads"} and not spec.get("source_path"):
            raise ValueError("choose an input file")
        run = self._new_run(spec.get("title", "Prepared " + spec.get("kind", "dataset")), spec)
        job = self._submit("prepare", run["id"], {"spec": spec})
        return {"run_id": run["id"], "asset_id": run["id"], "job_id": job["id"]}

    def _submit(self, kind, run_id, request, attempt=1):
        job_id = uuid.uuid4().hex
        output = self.workspace / "jobs" / job_id
        output.mkdir()
        request = {**request, "kind": kind, "output": str(output)}
        write_json(output / "request.json", request)
        job = {
            "id": job_id,
            "run_id": run_id,
            "kind": kind,
            "status": "queued",
            "attempt": attempt,
            "created_at": time.time(),
            "updated_at": time.time(),
            "progress": {"message": "Queued", "completed": 0, "total": 1},
            "request": request,
            "error": None,
            "result": None,
        }
        self._put("jobs", job)
        self.wake.set()
        return job

    def jobs(self):
        jobs = sorted(self._all("jobs"), key=lambda job: job["created_at"], reverse=True)
        queued = sorted([j for j in jobs if j["status"] == "queued"], key=lambda j: j["created_at"])
        positions = {job["id"]: index + 1 for index, job in enumerate(queued)}
        for job in jobs:
            job["queue_position"] = positions.get(job["id"])
            progress = self.workspace / "jobs" / job["id"] / "progress.json"
            if progress.exists() and job["status"] in {"running", "cancelling"}:
                job["progress"] = read_json(progress)
        return jobs

    def get_job(self, identity):
        job = next((job for job in self.jobs() if job["id"] == identity), None)
        if job is None:
            raise KeyError(identity)
        return job

    def job_action(self, identity, action):
        job = self._get("jobs", identity)
        if action == "cancel":
            if job["status"] == "queued":
                job["status"] = "cancelled"
                self._complete(job)
            elif job["status"] == "running":
                job["status"] = "cancelling"
            self._put("jobs", job)
            self.wake.set()
            return {"job": job}
        if action not in {"retry", "resume"} or job["status"] not in TERMINAL:
            raise ValueError("this job cannot perform that action")
        if action == "resume" and job["kind"] != "study":
            raise ValueError("Only studies support compatible resume; retry starts a new attempt")
        request = {k: v for k, v in job["request"].items() if k not in {"kind", "output"}}
        new = self._submit(job["kind"], job["run_id"], request, job["attempt"] + 1)
        return {"run_id": job["run_id"], "job_id": new["id"]}

    def action(self, identity, action, body=None):
        body = body or {}
        run = self.get_run(identity)
        if action == "archive":
            run.update(archived=bool(body.get("archived", True)), updated_at=time.time())
            return {"run": self._put("runs", run)}
        if action == "rename":
            title = str(body.get("title", "")).strip()
            if not title:
                raise ValueError("give the run a title")
            run.update(title=title[:160], updated_at=time.time())
            return {"run": self._put("runs", run)}
        if action == "rerun":
            recipe_path = self.workspace / "runs" / identity / "recipe.json"
            if not recipe_path.exists():
                raise ValueError(
                    "original regenerable inputs are unavailable; choose a new scenario"
                )
            changes = body.get("overrides")
            if changes is None:
                changes = {k: v for k, v in body.items() if k not in {"title", "operation_id"}}
            spec = self._merge_run_spec(run.get("spec", {}), changes)
            if not changes:
                spec["recipe"] = read_json(recipe_path)
            else:
                spec.pop("recipe", None)
            spec["title"] = body.get("title", run["title"] + " · rerun")
            return self.create_run(spec, parent_id=identity)
        if action not in {"verify", "reduce"}:
            raise ValueError("unknown run action")
        if not run.get("capabilities", {}).get(action):
            raise ValueError(
                "This artifact cannot "
                + action
                + "; "
                + run.get("compatibility", {}).get("detail", "capability unavailable")
            )
        request = {"artifact_path": run["artifact_path"]}
        if action == "reduce":
            child = self._new_run(
                run["title"] + " · reduced", parent_id=identity, relation="reduced_failure"
            )
            identity = child["id"]
            request.update({k: body[k] for k in ("max_runs", "max_seconds") if k in body})
        job = self._submit(action, identity, request)
        return {"run_id": identity, "job_id": job["id"]}

    def requests(self, identity, **query):
        run = self.get_run(identity)
        if not run.get("index_path"):
            return {"run_id": identity, "items": [], "total": 0, "status": run["status"]}
        allowed = {
            key: value
            for key, value in query.items()
            if key in {"search", "status", "offset", "limit"}
        }
        return {"run_id": identity, **query_index(run["index_path"], "requests", **allowed)}

    def events(self, identity, **query):
        run = self.get_run(identity)
        if not run.get("index_path"):
            return {"run_id": identity, "items": [], "total": 0, "status": run["status"]}
        allowed = {
            key: value
            for key, value in query.items()
            if key in {"request_id", "driver_id", "event_index", "offset", "limit"}
        }
        return {"run_id": identity, **query_index(run["index_path"], "events", **allowed)}

    def state(self, identity, event):
        run = self.get_run(identity)
        if not run.get("capabilities", {}).get("state"):
            return {
                "run_id": identity,
                "status": "unavailable",
                "before": None,
                "after": None,
                "detail": run.get("compatibility", {}).get("detail", "Exact state unavailable"),
            }
        event = int(event)
        if not 0 <= event < run.get("event_count", 0):
            raise ValueError("event index is outside the recorded trace")
        with self.lock:
            matches = [
                job
                for job in self.jobs()
                if job["run_id"] == identity
                and job["kind"] == "state"
                and job["request"].get("event_index") == event
                and not (job.get("result") or {}).get("evicted")
            ]
            if matches:
                job = matches[0]
                if job["status"] == "succeeded":
                    try:
                        cached = read_json(job["result"]["state_file"])
                        if (
                            not isinstance(cached, dict)
                            or cached.get("status") != "ready"
                            or cached.get("event_index") != event
                            or not isinstance(cached.get("before"), dict)
                            or not isinstance(cached.get("after"), dict)
                        ):
                            raise ValueError("invalid disposable state cache")
                        return {"run_id": identity, **cached}
                    except (KeyError, OSError, TypeError, ValueError):
                        job["result"] = {"evicted": True}
                        self._put("jobs", job)
                elif job["status"] in TERMINAL:
                    result = job.get("result") or {}
                    # A cancelled/interrupted attempt or worker infrastructure failure
                    # does not make the immutable evidence permanently uninspectable.
                    if job["status"] == "failed" and result.get("type") in {
                        "ValueError",
                        "CapturedFailure",
                        "Violation",
                    }:
                        return {
                            "run_id": identity,
                            "status": "unavailable",
                            "detail": job.get("error"),
                            "before": None,
                            "after": None,
                        }
                    job["result"] = {"evicted": True}
                    self._put("jobs", job)
            if not matches or job["status"] in TERMINAL:
                job = self._submit(
                    "state", identity, {"artifact_path": run["artifact_path"], "event_index": event}
                )
        return {
            "run_id": identity,
            "status": "queued",
            "job_id": job["id"],
            "event_index": event,
            "before": None,
            "after": None,
        }

    def frames(self, identity):
        run = self.get_run(identity)
        if not run.get("artifact_path") or not run.get("capabilities", {}).get("frames"):
            return {"run_id": identity, "frames": []}
        return {"run_id": identity, "frames": list(Evidence(run["artifact_path"]).frames)}

    def export(self, identity):
        run = self.get_run(identity)
        if not run.get("artifact_path"):
            raise ValueError("No completed evidence is available to export")
        envelope = {"run": portable_metadata(run)}
        recipe = self.workspace / "runs" / identity / "recipe.json"
        if recipe.exists():
            envelope["recipe"] = read_json(recipe)
        related = []
        envelope["related"] = []
        for child in run.get("children", []):
            if child.get("relation") != "healthy_control" or not child.get("artifact_path"):
                continue
            entry = f"related/{child['id']}"
            related.append((child["artifact_path"], entry))
            envelope["related"].append(
                {"entry": entry, "title": child["title"], "relation": child["relation"]}
            )
        return export_archive(run["artifact_path"], envelope, related)

    def compare(self, first, second):
        left, right = self.get_run(first), self.get_run(second)
        a, b = left.get("summary", {}), right.get("summary", {})
        source_a = a.get("environment", {}).get("execution_hash")
        source_b = b.get("environment", {}).get("execution_hash")
        paired = bool(a.get("workload_hash") and a.get("workload_hash") == b.get("workload_hash"))
        return {
            "runs": [left, right],
            "classification": "paired" if paired else "descriptive",
            "cross_version": bool(source_a and source_b and source_a != source_b),
            "note": (
                "Wait is conditional on commitment; model outcomes are not causal "
                "population evidence."
            ),
        }

    def operation(self, identity, scope, body, function):
        if not identity or not isinstance(identity, str) or len(identity) > 200:
            raise ValueError("operation_id is required")
        fingerprint = hashlib.sha256(canonical([scope, body])).hexdigest()
        with self.lock:
            existing = self.db.execute(
                "SELECT fingerprint,result FROM operations WHERE id=?", (identity,)
            ).fetchone()
            if existing:
                if existing[0] != fingerprint:
                    raise ValueError("operation_id was already used with a different request")
                return json.loads(existing[1])
            result = function()
            self.db.execute(
                "INSERT INTO operations VALUES (?,?,?)", (identity, fingerprint, json.dumps(result))
            )
            self.db.commit()
            return result

    def _queue(self):
        while not self.stopped.is_set():
            with self.lock:
                queued = sorted(
                    [j for j in self._all("jobs") if j["status"] == "queued"],
                    key=lambda j: j["created_at"],
                )
                if queued:
                    job = queued[0]
                    job.update(status="running", started_at=time.time())
                    self._put("jobs", job)
            if not queued:
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            if job["kind"] in {"execute", "index", "import", "study", "prepare", "reduce"}:
                run = self.get_run(job["run_id"])
                self._put("runs", {**run, "status": "running"})
            output = Path(job["request"]["output"])
            try:
                environment = os.environ.copy()
                # Both editable installs and installed wheels support managed workers.
                source_root = str(Path(__file__).resolve().parents[2])
                environment["PYTHONPATH"] = (
                    source_root + os.pathsep + environment.get("PYTHONPATH", "")
                )
                with (output / "worker.log").open("wb") as log:
                    self.process = subprocess.Popen(
                        [sys.executable, "-m", "hexfare.lab.worker", str(output / "request.json")],
                        stdout=log,
                        stderr=log,
                        env=environment,
                        start_new_session=os.name != "nt",
                    )
                    self.active_job = job["id"]
                    cancelling_at = None
                    while self.process.poll() is None:
                        status = self._get("jobs", job["id"])["status"]
                        if status == "cancelling" or self.stopped.is_set():
                            if cancelling_at is None:
                                cancelling_at = time.monotonic()
                                self._signal_process(signal.SIGINT)
                            elif time.monotonic() - cancelling_at > 3:
                                self._signal_process(signal.SIGKILL)
                        time.sleep(0.05)
                    result_file = output / "result.json"
                    result = read_json(result_file) if result_file.exists() else {}
                    current = self._get("jobs", job["id"])
                    if cancelling_at or current["status"] == "cancelling":
                        job.update(status="cancelled", error=None)
                    elif result.get("error") or self.process.returncode != 0:
                        job.update(
                            status="failed",
                            error=result.get("error", "Worker stopped before completing evidence"),
                        )
                    else:
                        job.update(status="succeeded", error=None)
                    job.update(result=result, finished_at=time.time())
                    job["updated_at"] = time.time()
                    job["progress"] = (
                        read_json(output / "progress.json")
                        if (output / "progress.json").exists()
                        else {}
                    )
                    if job["status"] == "succeeded":
                        job["progress"] = {
                            **job["progress"],
                            "message": "Finished",
                            "completed": 1,
                            "total": 1,
                        }
                    if job["kind"] == "state" and job["status"] == "succeeded":
                        job["result"] = {"state_file": str(result_file)}
                        retained = [
                            item
                            for item in self.jobs()
                            if item["kind"] == "state"
                            and item["status"] == "succeeded"
                            and not (item.get("result") or {}).get("evicted")
                        ]
                        for expired in retained[15:]:
                            state_file = (expired.get("result") or {}).get("state_file")
                            if state_file:
                                Path(state_file).unlink(missing_ok=True)
                            expired["result"] = {"evicted": True}
                            self._put("jobs", expired)
                    self._complete(job)
                    self._put("jobs", job)
            except Exception as exc:
                job.update(status="failed", error=str(exc), finished_at=time.time())
                self._complete(job)
                self._put("jobs", job)
            finally:
                self.process = None
                self.active_job = None

    def _signal_process(self, sig):
        if self.process is None or self.process.poll() is not None:
            return
        try:
            if os.name != "nt":
                os.killpg(self.process.pid, sig)
            elif sig == signal.SIGKILL:
                self.process.kill()
            else:
                self.process.terminate()
        except ProcessLookupError:
            pass

    def _complete(self, job):
        if job["kind"] == "state":
            return
        run = self.get_run(job["run_id"])
        result = job.get("result") or {}
        if job["status"] != "succeeded":
            if job["kind"] == "verify":
                detail = job.get("error") or "Verification was cancelled"
                classification = (
                    "cancelled"
                    if job["status"] in {"cancelled", "interrupted"}
                    else "incompatible"
                    if "differs" in detail or "environment" in detail
                    else "diverged"
                    if "diverg" in detail.lower()
                    else "error"
                )
                run["verification"] = {"status": classification, "detail": detail}
            else:
                run.update(status=job["status"], error=job.get("error"), updated_at=time.time())
            self._put("runs", run)
            return
        if job["kind"] == "verify":
            run["verification"] = {
                "status": "verified" if result["verification"]["verified"] else "diverged",
                **result["verification"],
                "checked_at": time.time(),
            }
        else:
            run.update(result.get("metadata", {}))
            if result.get("artifact_path"):
                run["artifact_path"] = result["artifact_path"]
            if (Path(job["request"]["output"]) / "index.sqlite3").exists():
                run["index_path"] = str(Path(job["request"]["output"]) / "index.sqlite3")
            run["status"] = result.get("study_status", "ready")
            if run["status"] == "complete":
                run["status"] = "ready"
            if result.get("verification"):
                run["verification"] = {
                    "status": "verified"
                    if result["verification"].get("verified")
                    else "not_verified",
                    **result["verification"],
                    "checked_at": time.time(),
                }
            recipe = result.get("recipe")
            if recipe:
                write_json(self.workspace / "runs" / run["id"] / "recipe.json", recipe)
            if result.get("reduction"):
                run["reduction"] = result["reduction"]
            imported = result.get("application", {}).get("run", {})
            if imported:
                run["origin_id"] = imported.get("id")
                run["spec"] = imported.get("spec", {})
            for child in result.get("children", []):
                entry = self._new_run(
                    child["title"], parent_id=run["id"], relation=child["relation"]
                )
                entry.update(
                    child["metadata"],
                    artifact_path=child["artifact_path"],
                    index_path=child["index_path"],
                    status="ready",
                    verification={
                        "status": "verified"
                        if child.get("verification", {}).get("verified")
                        else "not_verified",
                        **child.get("verification", {}),
                    },
                )
                if child.get("recipe"):
                    write_json(
                        self.workspace / "runs" / entry["id"] / "recipe.json", child["recipe"]
                    )
                self._put("runs", entry)
            if run.get("kind") == "study":
                self._register_arms(run)
        recipe_path = self.workspace / "runs" / run["id"] / "recipe.json"
        if recipe_path.exists():
            run.setdefault("capabilities", {})["rerun"] = True
        run["updated_at"] = time.time()
        self._put("runs", run)

    def _register_arms(self, run):
        report = run.get("report") or run.get("summary", {})
        existing = {
            child.get("artifact_path")
            for child in self._all("runs")
            if child.get("parent_id") == run["id"]
        }
        for arm in report.get("runs", []):
            if arm.get("status") != "complete" and not arm.get("failure_bundle"):
                continue
            path = (Path(run["artifact_path"]) / arm["path"]).resolve()
            if str(path) not in existing:
                entry = self._new_run(
                    f"{arm['arm']} · seed {arm['seed']} · window {arm['window']}",
                    parent_id=run["id"],
                    relation="study_arm" if arm.get("status") == "complete" else "failed_study_arm",
                )
                entry["external_id"] = arm["id"]
                self._put("runs", entry)
                self._submit("index", entry["id"], {"artifact_path": str(path)})

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stopped.set()
        self.wake.set()
        self.queue_thread.join(timeout=6)
        if self._sessions is not None:
            self._sessions.close()
        with self.lock:
            self.db.close()
        self._workspace_lock.close()


def portable_metadata(value):
    """Keep identity and configuration without machine-local lookup paths."""
    if isinstance(value, dict):
        return {
            key: portable_metadata(item)
            for key, item in value.items()
            if not key.endswith(("_path", "_paths")) and key != "children"
        }
    if isinstance(value, list):
        return [portable_metadata(item) for item in value]
    return value
