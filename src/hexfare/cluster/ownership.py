"""Stable identity ownership independent of a driver's moving position."""

from dataclasses import dataclass
from hashlib import blake2b


@dataclass(frozen=True, slots=True)
class ShardMap:
    version: int
    members: tuple[str, ...]

    def __post_init__(self):
        if self.version < 1 or not self.members or len(set(self.members)) != len(self.members):
            raise ValueError("version and distinct shard members are required")
        if any(not member or len(member) > 128 for member in self.members):
            raise ValueError("invalid shard member")
        object.__setattr__(self, "members", tuple(sorted(self.members)))

    def owner(self, kind: str, identity: str) -> str:
        if kind not in {"driver", "request"} or not identity:
            raise ValueError("unsupported identity")
        key = f"{kind}\0{identity}\0".encode()
        return max(
            self.members,
            key=lambda member: (
                int.from_bytes(blake2b(key + member.encode(), digest_size=16).digest(), "big"),
                member,
            ),
        )
