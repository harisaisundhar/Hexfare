"""Client-side monotonic authority observations across reconnects."""


class AuthorityFence:
    def __init__(self):
        self._seen: dict[str, tuple[int, int]] = {}

    def observe(self, shard: str, placement_version: int, epoch: int) -> bool:
        if not shard or placement_version < 1 or epoch < 1:
            raise ValueError("invalid authority identity")
        candidate = (placement_version, epoch)
        old = self._seen.get(shard)
        if old is not None and candidate < old:
            return False
        self._seen[shard] = candidate
        return True
