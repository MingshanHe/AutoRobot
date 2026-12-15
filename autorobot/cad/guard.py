"""A first check of a script the model wrote, before it runs. It reads the syntax tree and refuses what a modelling script never needs.

This is a filter against accidents and plain misuse, not a sandbox: the kernel tool also runs the script in a separate process without the
user's keys, and Fusion runs it inside Fusion.
"""
from __future__ import annotations

import ast

MODULES = {"math"}
BANNED_NAMES = {"open", "exec", "eval", "compile", "__import__", "input", "globals", "locals", "vars", "getattr", "setattr", "delattr", "breakpoint", "exit", "quit",
                "os", "sys", "subprocess", "socket", "shutil", "pathlib", "importlib", "builtins", "ctypes"}
BANNED_ATTRS = {"saveAs", "save", "close", "executeTextCommand", "deleteMe", "exportManager", "importManager", "dataFile", "activeDocument", "documents", "userInterface"}
MAX_CHARS = 40_000


class ScriptError(ValueError):
    """The script cannot run. `line` is the line in the model's own script."""
    def __init__(self, message: str, line: int | None = None):
        super().__init__(message)
        self.message, self.line = message, line


def check(source: str, extra_modules: tuple[str, ...] = ()) -> None:
    if len(source) > MAX_CHARS:
        raise ScriptError(f"The script has {len(source)} characters. The limit is {MAX_CHARS}")
    try:
        tree = ast.parse(source, "part.py")
    except SyntaxError as e:
        raise ScriptError(f"Syntax error: {e.msg}", e.lineno) from e
    allowed = MODULES | set(extra_modules)
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
            bad = [m for m in names if m.split(".")[0] not in allowed]
            if bad or (isinstance(n, ast.ImportFrom) and n.level):
                raise ScriptError(f"import {', '.join(bad) or '.'} is not allowed. A part script may import: {', '.join(sorted(allowed))}", n.lineno)
        elif isinstance(n, ast.Name) and n.id in BANNED_NAMES:
            raise ScriptError(f"{n.id} is not available in a part script", n.lineno)
        elif isinstance(n, ast.Attribute) and (n.attr.startswith("__") or n.attr in BANNED_ATTRS):
            raise ScriptError(f".{n.attr} is not allowed in a part script", n.lineno)
        elif isinstance(n, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.ClassDef)):
            raise ScriptError(f"{type(n).__name__} is not allowed in a part script", n.lineno)
