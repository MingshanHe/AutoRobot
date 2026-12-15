"""Something that was changed on two computers: both versions are kept until the user decides.

The version from here stays in the workspace and is used. A copy of the other one is in cache/sync/theirs/<id>/.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Callable

import yaml

from ..core import backup
from ..msg import msg
from ..paths import MODULES_DIR, home_dir, write_atomic
from .rules import unit

TEXT_MAX = 20_000               # of each side, for the interface
KEEP = ("mine", "theirs", "both")


def copy_dir(id: str) -> Path:
    return home_dir() / "cache" / "sync" / "theirs" / id


def put_folder(dst: Path, files: dict[str, bytes], check: Callable[[Path], bool] | None = None) -> bool:
    """Write a folder next to `dst`, then swap. So it is never half old and half new.

    False: the check failed, or the old folder is in use. Then nothing has changed.
    """
    new, old = dst.with_name(f".{dst.name}.new"), dst.with_name(f".{dst.name}.old")
    for d in (new, old):
        shutil.rmtree(d, ignore_errors=True)
    try:
        for p, d in files.items():
            write_atomic(new / p, d)
        if check and not check(new):
            return False
        if dst.exists():
            dst.rename(old)
        try:
            new.rename(dst)
        except OSError:
            if old.exists():
                old.rename(dst)
            raise
        return True
    except OSError:
        return False
    finally:
        for d in (new, old):
            shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- what the user sees
def describe(u: str, mine: dict[str, bytes], theirs: dict[str, bytes]) -> dict:
    """Save a copy of their version and describe both."""
    id = hashlib.sha1(u.encode()).hexdigest()[:10]
    shutil.rmtree(copy_dir(id), ignore_errors=True)
    for p, d in theirs.items():
        write_atomic(copy_dir(id) / p, d)
    return {"id": id, "path": u, "title": _title(u, mine) or _title(u, theirs) or u.rsplit("/", 1)[-1], "mine": _text(u, mine), "theirs": _text(u, theirs)}


def _docs(data: bytes) -> list[dict]:
    try:
        return [d for d in yaml.safe_load_all(data.decode("utf-8")) if isinstance(d, dict)]
    except (yaml.YAMLError, UnicodeDecodeError):
        return []


def _title(u: str, files: dict[str, bytes]) -> str:
    main = files.get(f"{u}/module.yaml") or (files.get(u) if u.endswith(".yaml") else None)
    return ", ".join(str(d["title"]) for d in _docs(main or b"") if d.get("title"))[:120]


def _text(u: str, files: dict[str, bytes]) -> str:
    """One side as text. The files of a module are shown one after the other."""
    rows = []
    for p, d in sorted(files.items()):
        try:
            t = d.decode("utf-8") if b"\0" not in d else f"({len(d)} bytes)"
        except UnicodeDecodeError:
            t = f"({len(d)} bytes)"
        rows.append(f"--- {p[len(u) + 1:]}\n{t}" if p != u else t)
    out = "\n".join(rows)
    return out if len(out) <= TEXT_MAX else out[:TEXT_MAX] + "\n..."


# ---------------------------------------------------------------- the decision
def settle(book: Any, id: str, keep: str) -> None:
    """The next sync uploads the decision."""
    c = book.conflicts.get(id)
    if c is None:
        raise ValueError(msg("This is already decided"))
    if keep not in KEEP:
        raise ValueError(msg("There is no option {}", keep))
    u, files = c["path"], c["files"]
    if keep != "mine":
        try:
            data = {p: (copy_dir(id) / p).read_bytes() for p in files}
        except OSError as e:
            raise ValueError(msg("The other version is not on this computer any more. Sync once and try again")) from e
        if keep == "both":
            _second(u, data)
        else:
            try:
                backup.discard(u)                   # the version from here can still be taken out of the trash
            except OSError as e:
                raise ValueError(msg("The files are in use by another program. Close it and try again")) from e
            _put(u, {p[len(u) + 1:]: d for p, d in data.items()})
    # What the repository has is known now, so whatever is different here is a change by this computer
    for p in [p for p in book.files if unit(p) == u]:
        del book.files[p]
    book.files.update({p: ["", s] for p, s in files.items()})
    del book.conflicts[id]
    book.save()
    shutil.rmtree(copy_dir(id), ignore_errors=True)


def _put(u: str, files: dict[str, bytes]) -> None:
    if "" in files:
        write_atomic(home_dir() / u, files[""])
    elif not put_folder(home_dir() / u, files):
        raise ValueError(msg("The files are in use by another program. Close it and try again"))


def _second(u: str, data: dict[str, bytes]) -> None:
    """Keep their version too, with the next free number in its name. Entries, printers, tasks and modules also get it in their id and title."""
    from ..library import reload_library
    home = home_dir()
    folder, name = u.rsplit("/", 1)
    module = u.startswith("modules/")
    stem, dot, ext = (name, "", "") if module or "." not in name else name.rpartition(".")
    docs = _docs(data[u]) if not module and ext == "yaml" else []
    taken = set(reload_library()) if u.startswith("library/") else set()
    n = 2
    while (home / folder / f"{stem}-{n}{dot}{ext}").exists() or any(f"{d.get('id')}-{n}" in taken for d in docs) or (module and (MODULES_DIR / f"{stem}-{n}").exists()):
        n += 1
    new = f"{folder}/{stem}-{n}{dot}{ext}"
    if module:
        files = {p[len(u) + 1:]: d for p, d in data.items()}
        if "module.yaml" in files:                  # only two lines change, so the comments in the file stay
            title = json.dumps(f"{_title(u, data)[:54] or stem} ({n})", ensure_ascii=False)
            text = re.sub(rb"(?m)^id:[^\r\n]*", lambda m: f"id: {stem}-{n}".encode(), files["module.yaml"], count=1)
            files["module.yaml"] = re.sub(rb"(?m)^title:[^\r\n]*", lambda m: f"title: {title}".encode(), text, count=1)
        _put(new, files)
    elif docs:
        for d in docs:
            if d.get("id"):
                d["id"] = f"{d['id']}-{n}"
            if d.get("title"):
                d["title"] = f"{str(d['title'])[:74]} ({n})"
        _put(new, {"": yaml.safe_dump_all(docs, allow_unicode=True, sort_keys=False, width=140).encode()})
    else:
        _put(new, {"": data[u]})
