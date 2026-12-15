"""Coordinate frames and 4x4 transforms. Units mm."""
from __future__ import annotations

import numpy as np

from ..ir import FrameSpec, IRError, Vec3, evaluate

FLIP = np.diag([1.0, -1.0, -1.0, 1.0])  # rotate 180 deg about x: two interfaces face each other


def vec(v: Vec3, env: dict[str, float]) -> np.ndarray:
    return np.array([evaluate(c, env) for c in v], dtype=float)


def make_frame(at, z, x=None) -> np.ndarray:
    z = np.asarray(z, float)
    n = np.linalg.norm(z)
    if n < 1e-9:
        raise IRError("The z axis of the frame has zero length")
    z = z / n
    if x is None:
        x = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 1.0, 0])
    x = np.asarray(x, float)
    x = x - z * (x @ z)
    n = np.linalg.norm(x)
    if n < 1e-6:
        raise IRError("The x and z axes of the frame are parallel")
    x = x / n
    t = np.eye(4)
    t[:3, 0], t[:3, 1], t[:3, 2], t[:3, 3] = x, np.cross(z, x), z, np.asarray(at, float)
    return t


def resolve(spec: FrameSpec, env: dict[str, float]) -> np.ndarray:
    return make_frame(vec(spec.at, env), vec(spec.z, env), vec(spec.x, env) if spec.x else None)


def rot_z(deg: float) -> np.ndarray:
    a = np.radians(deg)
    t = np.eye(4)
    t[0, 0] = t[1, 1] = np.cos(a)
    t[0, 1], t[1, 0] = -np.sin(a), np.sin(a)
    return t


def trans(x=0.0, y=0.0, z=0.0) -> np.ndarray:
    t = np.eye(4)
    t[:3, 3] = [x, y, z]
    return t


def inv(t: np.ndarray) -> np.ndarray:
    o = np.eye(4)
    o[:3, :3] = t[:3, :3].T
    o[:3, 3] = -t[:3, :3].T @ t[:3, 3]
    return o


def apply(t: np.ndarray, p) -> np.ndarray:
    p = np.asarray(p, float)
    return p @ t[:3, :3].T + t[:3, 3]


def quat(t: np.ndarray) -> np.ndarray:
    """Rotation matrix to quaternion (w, x, y, z)."""
    m = t[:3, :3]
    w = np.sqrt(max(0, 1 + m[0, 0] + m[1, 1] + m[2, 2])) / 2
    x = np.sqrt(max(0, 1 + m[0, 0] - m[1, 1] - m[2, 2])) / 2
    y = np.sqrt(max(0, 1 - m[0, 0] + m[1, 1] - m[2, 2])) / 2
    z = np.sqrt(max(0, 1 - m[0, 0] - m[1, 1] + m[2, 2])) / 2
    q = np.array([w, x, y, z])
    k = int(np.argmax(q))
    if k == 0:
        s = [1, np.sign(m[2, 1] - m[1, 2]), np.sign(m[0, 2] - m[2, 0]), np.sign(m[1, 0] - m[0, 1])]
    elif k == 1:
        s = [np.sign(m[2, 1] - m[1, 2]), 1, np.sign(m[1, 0] + m[0, 1]), np.sign(m[0, 2] + m[2, 0])]
    elif k == 2:
        s = [np.sign(m[0, 2] - m[2, 0]), np.sign(m[1, 0] + m[0, 1]), 1, np.sign(m[2, 1] + m[1, 2])]
    else:
        s = [np.sign(m[1, 0] - m[0, 1]), np.sign(m[0, 2] + m[2, 0]), np.sign(m[2, 1] + m[1, 2]), 1]
    s = np.where(np.array(s) == 0, 1, s)
    q = q * s
    return q / np.linalg.norm(q)
