"""Portable artifact provenance without user paths or machine identifiers."""

import hashlib
import platform
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def provenance() -> dict:
    root = Path(__file__).parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".js", ".css", ".html"}:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
    dependencies = {}
    for name in ("hexfare", "h3", "scipy", "numpy", "websockets"):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            pass
    lock = root.parent.parent / "uv.lock"
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "dependencies": dependencies,
        "source_hash": digest.hexdigest(),
        "lock_hash": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None,
    }
