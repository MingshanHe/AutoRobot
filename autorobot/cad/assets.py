"""Solids made by a design tool, kept as binary STL in mm under their SHA-256. A design names the hash, so a version always rebuilds from the same bytes."""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..paths import sub, write_atomic


def put(data: bytes) -> str:
    h = hashlib.sha256(data).hexdigest()
    f = sub("assets") / f"{h}.stl"
    if not f.exists():
        write_atomic(f, data)
    return h


def path(h: str) -> Path:
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        raise ValueError(f"{h!r} is not a mesh id")
    return sub("assets") / f"{h}.stl"
