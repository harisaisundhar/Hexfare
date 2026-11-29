"""Portable artifact provenance without user paths or machine identifiers."""

import hashlib
import platform
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def provenance() -> dict:
    root = Path(__file__).parent
    digest = hashlib.sha256()
    execution = hashlib.sha256()
    execution_modules = {
        "solver.py",
        "sim/world.py",
        "sim/checks.py",
        "sim/recipe.py",
        "sim/bugs.py",
        "sim/trace.py",
        "sim/motion.py",
        "sim/metrics.py",
        "data/trips.py",
    }
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".js", ".css", ".html"}:
            name = path.relative_to(root).as_posix()
            content = path.read_bytes()
            digest.update(name.encode())
            digest.update(b"\0")
            digest.update(content)
            if name.startswith(("core/", "geo/", "routing/")) or name in execution_modules:
                execution.update(name.encode() + b"\0" + content)
    dependencies = {}
    for name in ("hexfare", "h3", "scipy", "numpy", "websockets", "uvloop"):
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
        "execution_hash": execution.hexdigest(),
        "lock_hash": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None,
    }
