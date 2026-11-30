"""Verify the shipped evidence checksums, then re-execute the domain campaign."""

import argparse
import hashlib
import json
from pathlib import Path

from hexfare.cluster.campaign import replay


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    root = args.path.resolve()
    manifest = json.loads((root / "manifest.json").read_text())
    for name, expected in manifest["files"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError("evidence path escapes bundle")
        data = path.read_bytes()
        if {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()} != expected:
            raise ValueError(f"evidence mismatch: {name}")
    print(
        json.dumps(
            {"verified_files": len(manifest["files"]), "campaign": replay(root / "faults.json")},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
