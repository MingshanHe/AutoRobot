"""Simulators. An assembled design goes in, a SimResult with angles, torques and poses comes out.

MuJoCo is the only one so far. A new simulator is one function with the arguments of run.simulate that returns a SimResult,
and one entry in SIMULATORS. Everything that reads the result (checks, goals, replay in the app) stays as it is.
"""
from __future__ import annotations

from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from ..msg import msg

# id -> (title, the package it needs, where its function is)
SIMULATORS: dict[str, tuple[str, str, str]] = {"mujoco": ("MuJoCo", "mujoco", "autorobot.sim.run:simulate")}
DEFAULT = "mujoco"


def simulate(asm: Any, rules: dict, payload: dict | None = None, simulator: str = DEFAULT, **more: Any):
    """Run the motion of the design in the named simulator."""
    if simulator not in SIMULATORS:
        raise ValueError(msg("There is no simulator {}. Available: {}", simulator, ", ".join(SIMULATORS)))
    module, name = SIMULATORS[simulator][2].split(":")
    return getattr(import_module(module), name)(asm, rules, payload, **more)


def describe() -> list[dict]:
    """Every simulator with its version, and whether its package is installed."""
    out = []
    for i, (title, package, _) in SIMULATORS.items():
        try:
            v = version(package)
        except PackageNotFoundError:
            v = ""
        out.append({"id": i, "title": title, "version": v, "ready": bool(v)})
    return out
