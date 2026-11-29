"""A serialized reservation authority shared by the simulator and network host.

An offer is a revocable hold. Only accepting the exact live hold commits an
assignment; a location update can never release that obligation.
"""

from dataclasses import asdict

from hexfare.core.effects import Effect, Schedule, Send, Solve
from hexfare.core.events import (
    Accept,
    BatchFailed,
    BatchResult,
    Cancel,
    Complete,
    Disconnect,
    Event,
    Ping,
    Register,
    Ride,
    Timer,
)
from hexfare.core.model import Assignment, Config, Driver, Hold, Request, record
from hexfare.core.travel import TravelModel
from hexfare.geo.index import SpatialIndex, validate_position

TERMINAL = frozenset({"committed", "no_supply", "cancelled", "deadline_exceeded", "unavailable"})


class Dispatcher:
    def __init__(self, config: Config | None = None, *, routing: TravelModel | None = None):
        self.config = config or Config()
        if self.config.routing_hash != getattr(routing, "fingerprint", None):
            raise ValueError("dispatch routing model differs from configuration")
        self.routing = routing
        self.drivers: dict[str, Driver] = {}
        self.requests: dict[str, Request] = {}
        self.holds: dict[str, Hold] = {}
        self.assignments: dict[str, Assignment] = {}
        self.hold_results: dict[str, str] = {}
        self.index = SpatialIndex()
        self.now_us = 0
        self._counter = 0
        self._batch_scheduled = False
        self._batch_token: str | None = None
        self._jobs: dict[str, dict[tuple[str, str], int]] = {}
        self._effects: list[Effect] = []

    def step(self, event: Event, now_us: int) -> list[Effect]:
        if now_us < self.now_us:
            raise ValueError("actor time cannot move backwards")
        self.now_us = now_us
        self._effects = []
        match event:
            case Register():
                self._register(event)
            case Ping():
                self._ping(event)
            case Ride():
                self._ride(event)
            case Accept():
                self._accept(event)
            case Complete():
                self._complete(event)
            case Cancel():
                self._cancel(event)
            case Disconnect():
                self._disconnect(event)
            case Timer():
                self._timer(event)
            case BatchResult():
                self._batch_result(event)
            case BatchFailed():
                if self._jobs.pop(event.job_id, None) is not None:
                    for request in self.requests.values():
                        if request.status == "searching":
                            self._finish(request, "unavailable")
            case _:
                raise ValueError("unknown event")
        return self._effects

    def _id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter:08x}"

    def _send(self, audience: str, identity: str, kind: str, **data) -> None:
        self._effects.append(Send(audience, identity, kind, data))

    def _sync_index(self, driver: Driver) -> None:
        if driver.online and not driver.hold_id and not driver.assignment_id:
            self.index.update(driver.driver_id, driver.lat, driver.lon)
        else:
            self.index.remove(driver.driver_id)

    def _register(self, ev: Register) -> None:
        validate_position(ev.lat, ev.lon)
        driver = self.drivers.get(ev.driver_id)
        if driver is None:
            driver = Driver(ev.driver_id, ev.lat, ev.lon, seen_us=self.now_us)
            self.drivers[ev.driver_id] = driver
        else:
            if driver.hold_id:
                req = self.requests[self.holds[driver.hold_id].request_id]
                self._release(driver.hold_id)
                self._finish(req, "unavailable")
            driver.session += 1
            driver.seq = -1
            driver.revision += 1
            driver.lat, driver.lon = ev.lat, ev.lon
            driver.seen_us = self.now_us
            driver.online = True
        self._sync_index(driver)
        self._send(
            "driver",
            ev.driver_id,
            "Registered",
            session=driver.session,
            assignment_id=driver.assignment_id,
        )

    def _driver(self, identity: str, session: int) -> Driver | None:
        driver = self.drivers.get(identity)
        if driver is None or driver.session != session:
            self._send("driver", identity, "Error", code="stale_session")
            return None
        return driver

    def _ping(self, ev: Ping) -> None:
        validate_position(ev.lat, ev.lon)
        driver = self._driver(ev.driver_id, ev.session)
        if driver is None:
            return
        if ev.seq > driver.seq:
            driver.lat, driver.lon = ev.lat, ev.lon
            driver.seq = ev.seq
            driver.seen_us = self.now_us
            driver.revision += 1
            self._sync_index(driver)
        self._send("driver", ev.driver_id, "Pong", seq=ev.seq, applied_seq=driver.seq)

    def _ride(self, ev: Ride) -> None:
        validate_position(ev.lat, ev.lon)
        if not 0 < ev.patience_us <= 60_000_000:
            raise ValueError("patience must be in (0, 60 seconds]")
        req = self.requests.get(ev.request_id)
        if req is not None:
            if req.payload() != (ev.rider_id, ev.lat, ev.lon, ev.patience_us):
                self._send(
                    "rider", ev.rider_id, "Result", request_id=ev.request_id, status="conflict"
                )
            else:
                self._reply(req)
            return
        if len(self.requests) >= self.config.max_requests:
            self._send(
                "rider",
                ev.rider_id,
                "Result",
                request_id=ev.request_id,
                status="rejected",
                reason="run_request_limit",
            )
            return
        req = Request(
            ev.request_id, ev.rider_id, ev.lat, ev.lon, self.now_us, self.now_us + ev.patience_us
        )
        self.requests[ev.request_id] = req
        self._effects.append(Schedule(req.deadline_us, "request", req.request_id))
        if self.config.policy == "batch":
            self._queue_batch()
        else:
            self._search(req)

    def _candidates(self, req: Request) -> list[tuple[int, str]]:
        result = []
        for mm, identity in self.index.query(req.lat, req.lon, self.config.radius_m):
            driver = self.drivers[identity]
            if identity in req.attempted or self.now_us - driver.seen_us > self.config.freshness_us:
                continue
            if self.routing is None:
                cost = round(mm / self.config.speed_mps)
            else:
                route = self.routing.route((driver.lat, driver.lon), (req.lat, req.lon))
                if route is None:
                    continue
                cost = (route.duration_us + 999) // 1000
            result.append((cost, identity))
        return result

    def _search(self, req: Request) -> None:
        if req.status in TERMINAL or req.hold_id:
            return
        if self.now_us >= req.deadline_us:
            self._finish(req, "deadline_exceeded")
            return
        if self.routing is None:
            nearest = self.index.nearest(
                req.lat,
                req.lon,
                self.config.radius_m,
                eligible=lambda identity: (
                    identity not in req.attempted
                    and self.now_us - self.drivers[identity].seen_us <= self.config.freshness_us
                ),
                bucket_mm=self.config.speed_mps,
            )
            candidates = (
                [] if nearest is None else [(round(nearest[0] / self.config.speed_mps), nearest[1])]
            )
        else:
            candidates = self._candidates(req)
        if not candidates:
            self._finish(req, "no_supply")
            return
        pickup_ms, identity = min(candidates)
        self._reserve(req, self.drivers[identity], pickup_ms)

    def _reserve(self, req: Request, driver: Driver, pickup_ms: int) -> None:
        if driver.hold_id or driver.assignment_id or not driver.online:
            return
        hold = Hold(
            self._id("hold"),
            req.request_id,
            driver.driver_id,
            driver.session,
            min(self.now_us + self.config.lease_us, req.deadline_us),
            pickup_ms,
        )
        self.holds[hold.hold_id] = hold
        driver.hold_id = hold.hold_id
        driver.revision += 1
        req.hold_id = hold.hold_id
        req.status = "offered"
        req.attempted.add(driver.driver_id)
        self._sync_index(driver)
        self._effects.append(Schedule(hold.expires_us, "hold", hold.hold_id))
        self._send("driver", driver.driver_id, "Offer", **asdict(hold))

    def _release(self, identity: str) -> None:
        hold = self.holds.pop(identity, None)
        if hold is None:
            return
        driver, req = self.drivers[hold.driver_id], self.requests[hold.request_id]
        if driver.hold_id == identity:
            driver.hold_id = None
            driver.revision += 1
            self._sync_index(driver)
        if req.hold_id == identity:
            req.hold_id = None
            req.status = "searching"

    def _accept(self, ev: Accept) -> None:
        driver = self._driver(ev.driver_id, ev.session)
        if driver is None:
            return
        hold = self.holds.get(ev.hold_id)
        previous = self.hold_results.get(ev.hold_id)
        if hold is None and previous is not None:
            assignment = self.assignments[previous]
            if assignment.driver_id == ev.driver_id:
                self._send("driver", ev.driver_id, "Assigned", **asdict(assignment))
                return
        if hold is None or hold.driver_id != ev.driver_id or hold.session != ev.session:
            self._send("driver", ev.driver_id, "Error", code="stale_hold")
            return
        req = self.requests[hold.request_id]
        if self.now_us >= hold.expires_us or not ev.accepted:
            self._release(hold.hold_id)
            self._send("driver", ev.driver_id, "Error", code="expired_or_declined")
            self._search(req)
            return
        assignment = Assignment(
            self._id("trip"), req.request_id, driver.driver_id, self.now_us, hold.pickup_ms
        )
        self._release(hold.hold_id)
        driver.assignment_id = assignment.assignment_id
        driver.revision += 1
        self.assignments[assignment.assignment_id] = assignment
        self.hold_results[ev.hold_id] = assignment.assignment_id
        req.assignment_id = assignment.assignment_id
        self._sync_index(driver)
        self._send("driver", ev.driver_id, "Assigned", **asdict(assignment))
        self._finish(req, "committed")

    def _complete(self, ev: Complete) -> None:
        driver = self._driver(ev.driver_id, ev.session)
        if driver is None:
            return
        assignment = self.assignments.get(ev.assignment_id)
        if assignment is None or assignment.driver_id != driver.driver_id:
            self._send("driver", ev.driver_id, "Error", code="unknown_assignment")
            return
        if assignment.status == "active" and driver.assignment_id == ev.assignment_id:
            assignment.status = "completed"
            driver.assignment_id = None
            driver.revision += 1
            self._sync_index(driver)
        self._send(
            "driver",
            ev.driver_id,
            "Completed",
            assignment_id=ev.assignment_id,
            status=assignment.status,
        )

    def _cancel(self, ev: Cancel) -> None:
        req = self.requests.get(ev.request_id)
        if req is None or req.rider_id != ev.rider_id:
            self._send(
                "rider",
                ev.rider_id,
                "Result",
                request_id=ev.request_id,
                status="rejected",
                reason="unknown_request",
            )
            return
        if req.assignment_id:
            assignment = self.assignments[req.assignment_id]
            driver = self.drivers[assignment.driver_id]
            if assignment.status == "active":
                assignment.status = "cancelled"
                driver.assignment_id = None
                driver.revision += 1
                self._sync_index(driver)
                self._send(
                    "driver", driver.driver_id, "Cancelled", assignment_id=assignment.assignment_id
                )
            self._reply(req)
        elif req.status in TERMINAL:
            self._reply(req)
        else:
            if req.hold_id:
                self._release(req.hold_id)
            self._finish(req, "cancelled")

    def _disconnect(self, ev: Disconnect) -> None:
        driver = self.drivers.get(ev.driver_id)
        if driver is None or driver.session != ev.session:
            return
        driver.online = False
        driver.revision += 1
        self._sync_index(driver)

    def _reply(self, req: Request) -> None:
        self._send(
            "rider",
            req.rider_id,
            "Result",
            request_id=req.request_id,
            status=req.status,
            assignment_id=req.assignment_id,
            assignment_status=(
                self.assignments[req.assignment_id].status if req.assignment_id else None
            ),
        )

    def _finish(self, req: Request, status: str) -> None:
        req.status = status
        self._reply(req)

    def _timer(self, ev: Timer) -> None:
        if ev.kind == "hold":
            hold = self.holds.get(ev.identity)
            if hold and self.now_us >= hold.expires_us:
                req = self.requests[hold.request_id]
                self._release(hold.hold_id)
                self._search(req)
        elif ev.kind == "request":
            req = self.requests.get(ev.identity)
            if req and req.status not in TERMINAL and self.now_us >= req.deadline_us:
                if req.hold_id:
                    self._release(req.hold_id)
                self._finish(req, "deadline_exceeded")
        elif ev.kind == "batch" and ev.identity == self._batch_token:
            self._batch_scheduled = False
            self._batch_token = None
            self._make_batch()

    def _queue_batch(self) -> None:
        if not self._batch_scheduled and not self._jobs:
            self._batch_scheduled = True
            self._batch_token = self._id("window")
            self._effects.append(
                Schedule(self.now_us + self.config.batch_window_us, "batch", self._batch_token)
            )

    def _make_batch(self) -> None:
        requests = [r for r in self.requests.values() if r.status == "searching"]
        requests.sort(key=lambda r: (r.created_us, r.request_id))
        selected = requests[: self.config.batch_limit]
        edges = []
        for req in selected:
            if self.now_us >= req.deadline_us:
                self._finish(req, "deadline_exceeded")
                continue
            for cost, driver_id in self._candidates(req)[: self.config.candidate_limit]:
                edges.append((req.request_id, driver_id, self.drivers[driver_id].revision, cost))
        if not selected:
            return
        job_id = self._id("solve")
        self._jobs[job_id] = {(r, d): rev for r, d, rev, _ in edges}
        self._effects.append(Solve(job_id, tuple(edges), tuple(r.request_id for r in selected)))

    def _batch_result(self, ev: BatchResult) -> None:
        graph = self._jobs.pop(ev.job_id, None)
        if graph is None:
            return
        for request_id, driver_id, revision in ev.pairs:
            req, driver = self.requests.get(request_id), self.drivers.get(driver_id)
            if (
                graph.get((request_id, driver_id)) != revision
                or req is None
                or driver is None
                or req.status != "searching"
                or self.now_us >= req.deadline_us
                or driver.revision != revision
                or not driver.online
                or driver.assignment_id
                or driver.hold_id
            ):
                continue
            candidates = dict((d, cost) for cost, d in self._candidates(req))
            if driver_id in candidates:
                self._reserve(req, driver, candidates[driver_id])
        if any(r.status == "searching" for r in self.requests.values()):
            self._queue_batch()

    def snapshot(self) -> dict:
        return {
            "time_us": self.now_us,
            "freshness_us": self.config.freshness_us,
            "internal": {
                "counter": self._counter,
                "batch_token": self._batch_token,
                "hold_results": dict(sorted(self.hold_results.items())),
                "jobs": {
                    key: sorted((r, d, rev) for (r, d), rev in graph.items())
                    for key, graph in sorted(self._jobs.items())
                },
            },
            "drivers": [record(self.drivers[k]) for k in sorted(self.drivers)],
            "requests": [record(self.requests[k]) for k in sorted(self.requests)],
            "holds": [record(self.holds[k]) for k in sorted(self.holds)],
            "assignments": [record(self.assignments[k]) for k in sorted(self.assignments)],
        }
