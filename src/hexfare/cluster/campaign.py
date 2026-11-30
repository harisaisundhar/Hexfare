"""Deterministic durable-domain fault schedules, separate from live OS tests."""

import hashlib
import json
import random
import tempfile
from pathlib import Path

from hexfare.cluster.durable import DurableShard
from hexfare.cluster.ledger import Fenced, Ledger
from hexfare.cluster.ownership import ShardMap
from hexfare.core.events import Accept, Complete, Ping, Register, Ride, Timer, encode_event
from hexfare.storage import write_json


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run_seed(seed):
    rng = random.Random(seed)
    tape = []
    with tempfile.TemporaryDirectory(prefix="hexfare-fault-") as directory:
        ledger = Ledger(Path(directory) / "ledger.sqlite3")
        shards = {name: DurableShard(ledger, name) for name in ("s0", "s1")}
        placement = ShardMap(1, tuple(shards))
        now = 1

        def check():
            assignments = [
                a
                for shard in shards.values()
                for a in shard.assignments.values()
                if a.status == "active"
            ]
            require(len({a.driver_id for a in assignments}) == len(assignments), "double booking")
            require(len({a.request_id for a in assignments}) == len(assignments), "duplicate ride")
            for shard in shards.values():
                for driver in shard.drivers.values():
                    require(
                        not (driver.hold_id and driver.assignment_id), "hold overlaps assignment"
                    )

        def step(name, event):
            nonlocal now
            now += rng.randrange(1, 1000)
            effects = shards[name].step(event, now)
            check()
            tape.append(
                {
                    "shard": name,
                    "time_us": now,
                    "event": encode_event(event),
                    "state": digest(shards[name].snapshot()),
                }
            )
            return effects

        names = list(shards)
        rng.shuffle(names)
        for name in names:
            driver = f"{name}:d"
            request = f"{name}:r"
            step(name, Register(driver, 40.75, -73.98))
            ride = Ride(request, f"{name}:rider", 40.75, -73.98)
            coordinator = ledger.route_request(ride, placement)
            require(ledger.bind_executor(request, name) == name, "wrong initial executor")
            other = next(member for member in shards if member != name)
            require(ledger.bind_executor(request, other) == name, "duplicate executor admitted")
            tape.append(
                {
                    "fault": "duplicate_cross_shard_bind",
                    "request_id": request,
                    "executor": name,
                    "coordinator": list(coordinator),
                }
            )
            step(name, ride)
            step(name, ride)  # duplicate ingress after a lost response
            hold = next(iter(shards[name].holds.values()))
            tape.append({"fault": "partition_drop_ping_and_offer", "shard": name})
            # Dropped deliveries never acknowledge the durable offer.
            require(
                any(e["kind"] == "Offer" for e in ledger.pending_effects(name, "driver", driver)),
                "lost durable offer",
            )
            expired = bool(rng.randrange(2))
            if expired:
                now = hold.expires_us
            step(name, Accept(driver, 1, hold.hold_id))
            if not expired:
                step(name, Accept(driver, 1, hold.hold_id))
            before = shards[name].snapshot()
            old = shards[name]
            if rng.randrange(2):
                ledger.handoff(
                    name, expected_epoch=old.epoch, from_node=name, to_node=f"{name}:new"
                )
                node = f"{name}:new"
                fault = "handoff"
            else:
                node = name
                fault = "restart"
            shards[name] = DurableShard(ledger, name, node=node)
            require(shards[name].snapshot() == before, "recovery diverged")
            require(ledger.route_request(ride, placement) == coordinator, "coordinator moved")
            require(ledger.executor(request) == name, "executor lost on restart")
            tape.append({"fault": fault, "shard": name, "state": digest(before)})
            try:
                old.step(Ping(driver, 1, 99, 40.75, -73.98), now + 1)
            except Fenced:
                tape.append({"fault": "stale_owner_rejected", "shard": name})
            else:
                raise AssertionError("stale owner admitted a write")
            if not expired:
                assignment = next(iter(shards[name].assignments))
                step(name, Complete(driver, 1, assignment))
                step(name, Complete(driver, 1, assignment))
            else:
                now = max(now, ride.patience_us + 1)
                step(name, Timer("request", request))
            check()
        final = {name: shard.snapshot() for name, shard in shards.items()}
        ledger.close()
    return {"seed": seed, "tape": tape, "final_digest": digest(final)}


def campaign(path, seeds=100):
    if not 1 <= seeds <= 1000:
        raise ValueError("campaign seeds must be in [1,1000]")
    result = {
        "schema_version": 1,
        "kind": "durable-domain-fault-campaign",
        "scope": "virtual domain schedules; live IPC/OS faults covered separately",
        "runs": [run_seed(seed) for seed in range(seeds)],
    }
    result["digest"] = digest(result)
    write_json(path, result)
    return {"seeds": seeds, "violations": 0, "digest": result["digest"]}


def replay(path):
    result = json.loads(Path(path).read_text())
    expected = result.pop("digest")
    if digest(result) != expected:
        raise ValueError("campaign checksum mismatch")
    for run in result["runs"]:
        if run_seed(run["seed"]) != run:
            raise ValueError(f"fault schedule diverged at seed {run['seed']}")
    return {"verified_seeds": len(result["runs"]), "digest": expected}
