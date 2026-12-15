"""STL in, solid out. A mesh from a design tool only becomes a part when it is one closed solid."""
from __future__ import annotations

import manifold3d as m3
import numpy as np

from ..ir import IRError
from ..msg import msg
from . import assets

MERGE_MM = 1e-4         # corners closer than this are one corner: every STL triangle carries its own copies


def read_stl(data: bytes) -> tuple[np.ndarray, np.ndarray]:
    """Points (n, 3) and triangles (m, 3) of a binary or text STL, with shared corners merged."""
    n = int.from_bytes(data[80:84], "little") if len(data) >= 84 else -1
    if n >= 0 and len(data) == 84 + 50 * n:
        rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), count=n, offset=84)
        pts = rec["v"].reshape(-1, 3).astype(float)
    else:
        rows = [line.split()[1:4] for line in data.decode("ascii", "replace").splitlines() if line.strip().startswith("vertex")]
        if not rows or len(rows) % 3:
            raise IRError("The file is not an STL mesh")
        pts = np.array(rows, float)
    if not len(pts) or not np.isfinite(pts).all():
        raise IRError("The mesh has no triangles" if not len(pts) else "The mesh contains numbers that are not finite")
    _, first, back = np.unique(np.round(pts / MERGE_MM).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    tri = np.asarray(back).reshape(-1, 3)
    tri = tri[(tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])]
    return pts[first], tri


def solid_from_stl(data: bytes) -> m3.Manifold:
    v, f = read_stl(data)
    try:                                    # older kernels report a bad mesh in status(), newer ones raise
        s = m3.Manifold(m3.Mesh64(np.ascontiguousarray(v, np.float64), np.ascontiguousarray(f, np.uint64)))
        why = "" if s.status() == m3.Error.NoError else s.status().name
    except Exception as e:                  # noqa: BLE001  the kernel has its own error type, and not in every version
        why = str(e) or type(e).__name__
    if why:
        raise IRError(msg("The mesh is not one closed solid: {}", why))
    if not s.volume() > 1e-6:
        raise IRError("The mesh encloses no volume")
    return s.as_original()


_CACHE: dict[str, m3.Manifold] = {}


def solid(mesh_id: str) -> m3.Manifold:
    """The solid behind a mesh id of a design."""
    if mesh_id not in _CACHE:
        f = assets.path(mesh_id)
        if not f.exists():
            raise IRError(msg("The mesh {} is not in this workspace", mesh_id[:12]))
        if len(_CACHE) > 200:
            _CACHE.clear()
        _CACHE[mesh_id] = solid_from_stl(f.read_bytes())
    return _CACHE[mesh_id]
