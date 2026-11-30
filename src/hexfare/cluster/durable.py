"""Replay a shard's committed ingress before admitting new commands."""

import hashlib
import json
import uuid
from dataclasses import asdict

from hexfare.cluster.ledger import Fenced, Ledger
from hexfare.core.dispatch import TERMINAL, Dispatcher
from hexfare.core.effects import Schedule, Send
from hexfare.core.events import decode_event
from hexfare.core.model import Config


class DurableShard:
    def __init__(
        self, ledger: Ledger, shard: str, config: Config | None = None, *, node: str | None = None
    ):
        config = config or Config()
        if config.policy != "greedy" or config.routing_hash is not None:
            raise ValueError("durable replay currently supports greedy distance dispatch")
        self.ledger = ledger
        self.shard = shard
        self.node = node or shard
        self.actor = Dispatcher(config)
        self.holder = uuid.uuid4().hex
        self.poisoned = False
        # Fence the previous process before reading the final replay prefix.
        config_json = json.dumps(asdict(config), sort_keys=True, separators=(",", ":"))
        self.epoch = ledger.claim(shard, self.holder, config_json, self.node)
        self.placement_version = ledger.placement(shard)[0]
        expected_seq = 1
        for seq, _epoch, now_us, command, digest in ledger.history(shard):
            if seq != expected_seq:
                raise ValueError("ingress sequence gap")
            self.actor.step(decode_event(command), now_us)
            if self._digest() != digest:
                raise ValueError(f"durable replay diverged at sequence {seq}")
            expected_seq += 1
        self.next_seq = expected_seq
        self.resume_us = self.actor.now_us + ledger.elapsed_since_last_us(shard)

    @property
    def now_us(self):
        return self.actor.now_us

    def step(self, event, now_us):
        if self.poisoned:
            raise Fenced("shard cannot serve after a failed durable append")
        # No effects are visible until the transition is durably appended.
        effects = self.actor.step(event, now_us)
        try:
            seq = self.ledger.append(
                self.shard,
                self.holder,
                self.epoch,
                now_us,
                event,
                self._digest(),
                [
                    effect
                    for effect in effects
                    if isinstance(effect, Send)
                    and effect.kind in {"Offer", "Assigned", "Result", "Cancelled", "Completed"}
                ],
            )
            if seq != self.next_seq:
                raise Fenced("unexpected ingress sequence")
        except Exception:
            self.poisoned = True
            raise
        self.next_seq += 1
        return effects

    def _digest(self):
        state = json.dumps(self.actor.snapshot(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(state.encode()).hexdigest()

    def snapshot(self):
        if self.poisoned:
            raise Fenced("uncommitted state cannot be observed")
        return self.actor.snapshot()

    def pending_schedules(self):
        """Recreate timers after replay; stale timers remain safe in Dispatcher."""
        result = [
            Schedule(req.deadline_us, "request", req.request_id)
            for req in self.actor.requests.values()
            if req.status not in TERMINAL
        ]
        result.extend(
            Schedule(hold.expires_us, "hold", hold.hold_id) for hold in self.actor.holds.values()
        )
        return sorted(result, key=lambda item: (item.at_us, item.kind, item.identity))

    def __getattr__(self, name):
        return getattr(self.actor, name)
