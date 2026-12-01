"""Read adapters and disposable indexes around immutable, existing evidence formats."""

import hashlib
import io
import json
import re
import sqlite3
import stat
import time
import zipfile
from pathlib import Path

from hexfare.core.effects import Solve
from hexfare.core.events import decode_event
from hexfare.core.model import record
from hexfare.provenance import provenance
from hexfare.sim.artifacts import ensure_compatible, load_bundle, replay_bundle
from hexfare.sim.checks import Violation
from hexfare.sim.recipe import actor_for, evaluate
from hexfare.sim.runs import load_run, replay_run
from hexfare.sim.trace import FileTrace, canonical
from hexfare.sim.world import CapturedFailure, Recorder, replay

MAX_FILE = 64 * 1024 * 1024
MAX_IMPORT = 256 * 1024 * 1024


def read_json(path):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > MAX_FILE:
        raise ValueError("invalid or oversized evidence file")
    return json.loads(path.read_text())


def compatibility(environment, config=None, fingerprint=None):
    if not environment:
        return {"compatible": False, "detail": "No recorded environment; inspection only."}
    current = provenance()
    try:
        ensure_compatible(
            {"environment": environment, "config": config or {}, "fingerprint": fingerprint or {}}
        )
        compatible, detail = True, "Recorded execution environment is compatible."
    except (ValueError, KeyError, TypeError) as exc:
        compatible, detail = False, str(exc)
    return {"compatible": compatible, "detail": detail, "expected": environment, "actual": current}


class Evidence:
    def __init__(self, path):
        self.path = Path(path)
        self.recipe = None
        self.failure = None
        self.frames = []
        self.summary = {}
        self.manifest = {}
        self.report = None
        self.final = None
        self.routing = None
        if self.path.is_dir() and (self.path / "report.json").exists():
            self.kind = "study"
            self.report = read_json(self.path / "report.json")
            if self.report.get("experiment") != "paired_research_lab":
                raise ValueError("unsupported study report")
            for arm in self.report.get("runs", []):
                if arm.get("status") == "complete":
                    child = (self.path / arm["path"]).resolve()
                    if not child.is_relative_to(self.path.resolve()):
                        raise ValueError("study child escapes its directory")
                    Evidence(child)
            self.summary = self.report
            self.tape = []
        elif self.path.is_dir() or self.path.name == "manifest.json":
            self.path = self.path if self.path.is_dir() else self.path.parent
            manifest = read_json(self.path / "manifest.json")
            version = manifest.get("schema_version")
            if version == 3:
                self.kind = "run"
                self.manifest, self.summary = load_run(self.path)
                self.tape = self.summary["tape"]
                self.frames = self.summary["frames"]
                self.final = read_json(self.path / "final_state.json")
                self.routing = self.summary.get("routing")
            elif version == 2:
                self.kind = "failure"
                self.manifest, data = load_bundle(self.path)
                self.tape, self.failure = data["trace.jsonl"], data["failure.json"]
                self.recipe = data["recipe.json"]
                self.routing = data.get("routing.json")
                self.summary = {
                    "config": manifest.get("config", {}),
                    "scenario": (self.recipe or {}).get("scenario", {}),
                }
            elif manifest.get("artifact_kind") == "directed_control":
                self.kind = "control"
                self.manifest = manifest
                if set(manifest.get("files", {})) != {"recipe.json", "trace.jsonl"}:
                    raise ValueError("invalid directed control files")
                for name, expected in manifest["files"].items():
                    file = self.path / name
                    if file.is_symlink() or file.stat().st_size > MAX_FILE:
                        raise ValueError("invalid directed control file")
                    content = file.read_bytes()
                    if hashlib.sha256(content).hexdigest() != expected:
                        raise ValueError("control evidence checksum mismatch")
                self.recipe = read_json(self.path / "recipe.json")
                self.tape = FileTrace(self.path / "trace.jsonl")
                self.summary = {"config": self.recipe.get("config", {})}
            else:
                raise ValueError("unsupported evidence manifest")
        else:
            value = read_json(self.path)
            if not isinstance(value, dict):
                raise ValueError("artifact must be a JSON object")
            if value.get("kind") == "durable-domain-fault-campaign":
                from hexfare.cluster.campaign import digest

                if digest({k: v for k, v in value.items() if k != "digest"}) != value["digest"]:
                    raise ValueError("campaign checksum mismatch")
                self.kind, self.summary, self.tape = "campaign", value, []
            elif value.get("schema_version") == 1 and "tape" in value:
                if (
                    not isinstance(value.get("config"), dict)
                    or not isinstance(value.get("tape"), list)
                    or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("trace_hash", "")))
                ):
                    raise ValueError(
                        "legacy run requires config, trace rows and a valid trace hash"
                    )
                previous_time = -1
                for row in value["tape"]:
                    if (
                        not isinstance(row, dict)
                        or type(row.get("at_us")) is not int
                        or row["at_us"] < previous_time
                        or not isinstance(row.get("event"), dict)
                        or not isinstance(row.get("effects"), list)
                    ):
                        raise ValueError("legacy trace row is malformed")
                    try:
                        decode_event(row["event"])
                    except (TypeError, KeyError) as exc:
                        raise ValueError("legacy trace has an invalid event") from exc
                    previous_time = row["at_us"]
                self.kind = "legacy"
                self.summary = value
                self.tape = value["tape"]
                self.frames = value.get("frames", [])
                self.final = value.get("final_state")
                self.routing = value.get("routing")
            elif value.get("calibration_hash"):
                from hexfare.routing.road import fingerprint

                if (
                    fingerprint({k: v for k, v in value.items() if k != "calibration_hash"})
                    != value["calibration_hash"]
                ):
                    raise ValueError("calibration checksum mismatch")
                self.kind, self.summary, self.tape = "calibration", value, []
            elif value.get("dataset_hash"):
                from hexfare.data.trips import validate_workload

                validate_workload(value)
                self.kind, self.summary, self.tape = "dataset", value, []
            elif value.get("graph_hash"):
                from hexfare.routing.graph import validate_graph

                validate_graph(value)
                self.kind, self.summary, self.tape = "roads", value, []
            else:
                raise ValueError("unsupported artifact; select a run, failure, study or campaign")
        self.environment = self.manifest.get("environment", self.summary.get("environment"))
        self.compatibility = compatibility(
            self.environment, self.summary.get("config"), self.manifest.get("fingerprint")
        )

    def rows(self):
        return iter(self.tape)

    def metadata(self):
        summary = {
            k: v
            for k, v in self.summary.items()
            if k
            not in {"tape", "frames", "final_state", "routing", "demand", "trips", "nodes", "edges"}
        }
        compatible = self.compatibility["compatible"]
        executable = self.kind in {"run", "legacy", "failure", "control", "study", "campaign"}
        return {
            "kind": self.kind,
            "summary": summary,
            "failure": self.failure,
            "report": self.report,
            "integrity": {
                "status": "unchecksummed" if self.kind == "legacy" else "valid",
                "detail": "Legacy structure checked; exact replay verifies its trace hash."
                if self.kind == "legacy"
                else "Artifact checksums validated.",
            },
            "compatibility": self.compatibility,
            "capabilities": {
                "inspect": True,
                "verify": executable and (compatible or self.kind == "campaign"),
                "state": compatible and self.kind in {"run", "legacy", "failure", "control"},
                "frames": bool(self.frames),
                "export": True,
                "rerun": bool(self.recipe),
                "reduce": compatible
                and self.kind == "failure"
                and bool(self.recipe)
                and (self.failure or {}).get("phase")
                not in {"solver", "capture", "harness", "routing"},
            },
        }

    def verify(self):
        if self.kind == "study":
            results = []
            for arm in self.report.get("runs", []):
                if arm.get("status") == "complete":
                    results.append(Evidence(self.path / arm["path"]).verify())
            return {
                "verified": bool(results) and all(r["verified"] for r in results),
                "arms": len(results),
            }
        if self.kind == "campaign":
            from hexfare.cluster.campaign import replay as campaign_replay

            return {"verified": True, "campaign": campaign_replay(self.path)}
        if not self.compatibility["compatible"]:
            raise ValueError(self.compatibility["detail"])
        if self.kind == "run":
            return replay_run(self.path)
        if self.kind == "failure":
            return replay_bundle(self.path)
        if self.kind == "control":
            execution = evaluate(self.recipe, control=True)
            if (
                execution.get("outcome") != "CLEAN"
                or execution.get("trace_hash") != self.manifest["trace_hash"]
            ):
                raise ValueError("healthy control diverged")
            return {
                "verified": True,
                "events": len(execution["tape"]),
                "trace_hash": execution["trace_hash"],
            }
        return replay(self.summary)


def apply_row(recorder, row):
    """The observation vocabulary from sim.artifacts._replay, with canonical comparison."""
    try:
        observation = row.get("observation")
        if observation == "finalize":
            recorder.finalize()
        elif observation == "harness":
            if len(recorder.tape) < 2_000_000 or row["failure"]["check_id"] != "STORM":
                raise ValueError("unsupported harness observation")
            recorder.fail(Violation("STORM", "two million event budget exceeded"), "harness")
        elif observation == "capture":
            if not recorder.tape.near_limit or row["failure"]["check_id"] != "TRACE_BUDGET":
                raise ValueError("unsupported capture observation")
            recorder.fail(
                Violation("TRACE_BUDGET", "trace byte budget exhausted before next step"), "capture"
            )
        elif observation == "solver":
            if {"type": "Solve", "data": row["effect"]} not in recorder.tape[-1].get("effects", []):
                raise ValueError("solver observation has no preceding solve effect")
            recorder.solve(Solve(**row["effect"]))
        elif observation == "routing":
            recorder.route(
                row["start"], row["end"], row["request_id"], row["at_us"], required=row["required"]
            )
        else:
            recorder.apply(decode_event(row["event"]), row["at_us"])
    except CapturedFailure:
        pass
    if canonical(recorder.tape[-1]) != canonical(row):
        raise ValueError("reconstructed event differs from recorded evidence")


def inspect_state(path, event_index):
    evidence = Evidence(path)
    if not evidence.compatibility["compatible"]:
        raise ValueError(evidence.compatibility["detail"])
    recipe = evidence.recipe or {}
    mutation = evidence.manifest.get("mutation_id") if evidence.kind == "failure" else None
    recorder = Recorder(
        actor_for(
            mutation, evidence.summary.get("config", recipe.get("config", {})), evidence.routing
        ),
        trace_limits=evidence.manifest.get("trace_limits"),
    )
    before, after = None, None
    try:
        for index, row in enumerate(evidence.rows()):
            if index == event_index:
                before = participant_state(recorder.actor, row)
            apply_row(recorder, row)
            if index == event_index:
                after = participant_state(recorder.actor, row)
                return {
                    "status": "ready",
                    "event_index": index,
                    "before": before,
                    "after": after,
                    "event": row,
                }
        raise ValueError("event index is outside the recorded trace")
    finally:
        recorder.tape.close()


def participant_state(actor, row):
    """Exact, bounded participant state rather than copies of the entire retained world."""
    identities = {"request_id": set(), "driver_id": set(), "hold_id": set(), "assignment_id": set()}

    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in identities and isinstance(item, str):
                    identities[key].add(item)
                elif isinstance(item, (dict, list)):
                    collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(row)
    for _ in range(2):
        for name, singular in (
            ("requests", "request_id"),
            ("holds", "hold_id"),
            ("assignments", "assignment_id"),
            ("drivers", "driver_id"),
        ):
            records = getattr(actor, name)
            for identity in tuple(identities[singular])[:50]:
                if identity in records:
                    collect(record(records[identity]))
    state = {
        "time_us": actor.now_us,
        "scope": "event participants",
        "visible_limit": 50,
        "stats": {
            "drivers": len(actor.drivers),
            "requests": len(actor.requests),
            "assignments": len(actor.assignments),
            "holds": len(actor.holds),
        },
    }
    for name, singular in (
        ("requests", "request_id"),
        ("holds", "hold_id"),
        ("assignments", "assignment_id"),
        ("drivers", "driver_id"),
    ):
        records = getattr(actor, name)
        state[name] = [
            record(records[key]) for key in sorted(identities[singular])[:50] if key in records
        ]
    return state


def index_evidence(path, index_path):
    """Store event offsets and recorded entity projections outside the evidence directory."""
    evidence = Evidence(path)
    index_path = Path(index_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(index_path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, at_us INTEGER, type TEXT,
            request_ids TEXT, driver_ids TEXT, payload TEXT);
        CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, created_us INTEGER, status TEXT,
            payload TEXT);
        DELETE FROM events; DELETE FROM requests;
    """)
    requests, holds, assignments = {}, {}, {}
    failure_event = None
    for index, row in enumerate(evidence.rows()):
        event = row.get("event", {})
        data = event.get("data", {})
        request_ids, driver_ids = set(), set()
        request_id = data.get("request_id") or row.get("request_id")
        if data.get("hold_id") in holds:
            request_id = holds[data["hold_id"]]
        if data.get("assignment_id") in assignments:
            request_id = assignments[data["assignment_id"]]
        if request_id:
            request_ids.add(request_id)
        if data.get("driver_id"):
            driver_ids.add(data["driver_id"])
        if event.get("type") == "Ride":
            requests.setdefault(
                request_id, {**data, "created_us": row["at_us"], "status": "searching"}
            )
        for effect in row.get("effects") or []:
            outer = effect.get("data", {})
            body = outer.get("data", outer)
            rid = body.get("request_id")
            if rid:
                request_ids.add(rid)
                requests.setdefault(
                    rid, {"request_id": rid, "created_us": row["at_us"], "status": "searching"}
                )
                if body.get("status"):
                    requests[rid]["status"] = body["status"]
                for key in ("assignment_id", "hold_id", "reason"):
                    if body.get(key) is not None:
                        requests[rid][key] = body[key]
                if body.get("hold_id"):
                    holds[body["hold_id"]] = rid
                if body.get("assignment_id"):
                    assignments[body["assignment_id"]] = rid
            if body.get("driver_id"):
                driver_ids.add(body["driver_id"])
        roots = (row.get("failure") or {}).get("subject_roots", {})
        if roots.get("request_id"):
            request_ids.add(roots["request_id"])
        if roots.get("driver_id"):
            driver_ids.add(roots["driver_id"])
        if row.get("failure"):
            failure_event = index
        item = {
            **row,
            "index": index,
            "type": event.get("type", row.get("observation", "Observation")),
            "request_ids": sorted(request_ids),
            "driver_ids": sorted(driver_ids),
        }
        db.execute(
            "INSERT INTO events VALUES (?,?,?,?,?,?)",
            (
                index,
                row.get("at_us", 0),
                item["type"],
                json.dumps(sorted(request_ids)),
                json.dumps(sorted(driver_ids)),
                json.dumps(item),
            ),
        )
    if evidence.final:
        for request in evidence.final.get("requests", []):
            requests[request["request_id"]] = request
    for request_id, request in requests.items():
        db.execute(
            "INSERT INTO requests VALUES (?,?,?,?)",
            (
                request_id,
                request.get("created_us", 0),
                request.get("status", "unknown"),
                json.dumps(request),
            ),
        )
    count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    db.commit()
    db.close()
    return {**evidence.metadata(), "event_count": count, "failure_event": failure_event}


def query_index(
    index_path,
    collection,
    *,
    search="",
    status="",
    request_id="",
    driver_id="",
    event_index=None,
    offset=0,
    limit=50,
):
    if collection not in {"requests", "events"}:
        raise ValueError("invalid evidence collection")
    offset, limit = max(0, int(offset)), max(1, min(200, int(limit)))
    db = sqlite3.connect(index_path)
    where, params = [], []
    if collection == "requests":
        if search:
            where.append("id LIKE ?")
            params.append(f"%{search}%")
        if status:
            where.append("status=?")
            params.append(status)
        order = "created_us DESC,id"
    else:
        if event_index is not None:
            where.append("seq=?")
            params.append(int(event_index))
        if request_id:
            where.append("EXISTS (SELECT 1 FROM json_each(events.request_ids) WHERE value=?)")
            params.append(request_id)
        if driver_id:
            where.append("EXISTS (SELECT 1 FROM json_each(events.driver_ids) WHERE value=?)")
            params.append(driver_id)
        order = "seq"
    clause = " WHERE " + " AND ".join(where) if where else ""
    total = db.execute(f"SELECT COUNT(*) FROM {collection}{clause}", params).fetchone()[0]
    rows = db.execute(
        f"SELECT payload FROM {collection}{clause} ORDER BY {order} LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    db.close()
    return {
        "items": [json.loads(row[0]) for row in rows],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def extract_archive(content, destination):
    """Reject traversal, links and oversized archives before extracting any member."""
    if len(content) > MAX_IMPORT:
        raise ValueError("import exceeds 256 MiB limit")
    destination = Path(destination)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 2000 or sum(item.file_size for item in entries) > MAX_IMPORT:
            raise ValueError("archive exceeds import budget")
        seen = set()
        for item in entries:
            name = item.filename
            path = Path(name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in name
                or ":" in name
                or name in seen
                or stat.S_ISLNK(item.external_attr >> 16)
                or item.file_size > MAX_FILE
            ):
                raise ValueError("unsafe archive member")
            seen.add(name)
        destination.mkdir(parents=True)
        for item in entries:
            target = destination / item.filename
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, target.open("xb") as stream:
                    remaining = MAX_FILE
                    while chunk := source.read(min(65536, remaining + 1)):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise ValueError("archive member exceeds limit")
                        stream.write(chunk)
    export = destination / "export.json"
    if export.exists():
        manifest = read_json(export)
        declared = manifest.get("files", {})
        actual = {
            file.relative_to(destination).as_posix()
            for file in destination.rglob("*")
            if file.is_file() and file != export
        }
        if set(declared) != actual:
            raise ValueError("export manifest file coverage differs")
        entry = Path(manifest.get("entry", ""))
        if (
            not entry.parts
            or entry.is_absolute()
            or ".." in entry.parts
            or "\\" in str(entry)
            or ":" in str(entry)
            or not (destination / entry).resolve().is_relative_to(destination.resolve())
            or not (destination / entry).exists()
        ):
            raise ValueError("export entry escapes or is absent")
        for name, expected in declared.items():
            file = destination / name
            if not file.resolve().is_relative_to(destination.resolve()):
                raise ValueError("export manifest path escapes directory")
            if hashlib.sha256(file.read_bytes()).hexdigest() != expected:
                raise ValueError("export checksum mismatch")
        return destination / entry
    if (destination / "manifest.json").exists() or (destination / "report.json").exists():
        return destination
    children = list(destination.iterdir())
    if len(children) == 1:
        return children[0]
    raise ValueError("archive has no recognized root evidence")


def export_archive(path, envelope=None, related=()):
    path = Path(path)
    buffer = io.BytesIO()
    files = {}
    entry = "evidence" if path.is_dir() else "evidence/" + path.name
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        total = 0
        for root, prefix in [(path, "evidence"), *related]:
            root = Path(root)
            sources = sorted(root.rglob("*")) if root.is_dir() else [root]
            for file in sources:
                if file.is_symlink():
                    raise ValueError("cannot export linked evidence")
                if file.is_file():
                    if file.stat().st_size > MAX_FILE:
                        raise ValueError("evidence file exceeds portable export budget")
                    name = (
                        prefix
                        + "/"
                        + (file.relative_to(root).as_posix() if root.is_dir() else file.name)
                    )
                    content = file.read_bytes()
                    total += len(content)
                    if total > MAX_IMPORT or len(files) >= 1998:
                        raise ValueError("evidence exceeds the portable export budget")
                    files[name] = hashlib.sha256(content).hexdigest()
                    archive.writestr(name, content)
        if envelope:
            content = canonical(envelope)
            files["application.json"] = hashlib.sha256(content).hexdigest()
            archive.writestr("application.json", content)
        archive.writestr(
            "export.json",
            canonical({"version": 1, "entry": entry, "files": files, "created_at": time.time()}),
        )
    return buffer.getvalue()
