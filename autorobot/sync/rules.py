"""What is synced, and how two versions of the same file come together. No network and no state in here.

The repository has the same layout as the workspace. Anything that has no line in RULES stays on this computer.
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from typing import Any, Callable
from urllib.parse import urlsplit

import yaml

FORMAT = 1
MARKER = "autorobot.json"                   # says that a repository belongs to AutoRobot, and in which format it is
TOP = ("library", "modules", "printers", "tasks", "projects", "snapshots", "deleted")
LOCAL_KEYS = ("github", "slicer", "first_start_done", "devices")        # settings that belong to one computer. devices: the serial ports that version 1.0 kept
MAX_FILE = 40 * 2**20

_P, _R = r"projects/[a-z0-9][a-z0-9-]{0,60}", r"/runs/[0-9a-z-]{6,40}"
_V = _P + _R + r"/v\d+"
# How both-sided changes are handled. settings, fields, events: merged. once: never changes, the first one stays. pick: the user decides
RULES: list[tuple[re.Pattern, str]] = [(re.compile(p), how) for p, how in (
    (r"settings\.yaml", "settings"),
    (r"library/.+\.yaml", "pick"),
    (r"printers/[^/]+\.yaml", "pick"),
    (r"tasks/.+\.yaml", "pick"),
    (r"modules/[a-z][a-z0-9-]{1,40}/.+", "pick"),
    (r"snapshots/modules/[a-z][a-z0-9-]{1,40}-[0-9a-f]{12}/.+", "once"),
    (r"snapshots/library/[0-9a-f]{12}\.json", "once"),
    (r"deleted/[^/]+\.yaml", "once"),
    (_P + r"/project\.yaml", "fields"),
    (_P + r"/files/[^/]+", "pick"),
    (_P + r"/made/.+\.yaml", "fields"),
    (_P + r"/made/.+", "pick"),
    (_P + _R + r"/run\.yaml", "fields"),
    (_P + _R + r"/events\.jsonl", "events"),
    (_P + _R + r"/turns/\d+\.json", "turns"),
    (_V + r"/design\.json", "once"),
    (_V + r"/(version\.yaml|reports\.json|extra\.json)", "fields"),
)]
_FOLDERS = re.compile(r"(modules/[^/]+|snapshots/modules/[^/]+)/.+")


@lru_cache(maxsize=200_000)
def how(path: str, traces: bool = False) -> str | None:
    """None: this file is not synced. Conversations only when the user asked for it."""
    h = next((h for p, h in RULES if p.fullmatch(path)), None)
    return ("once" if traces else None) if h == "turns" else h


@lru_cache(maxsize=200_000)
def unit(path: str) -> str:
    """Files that only make sense together are compared, taken and left out together."""
    m = _FOLDERS.fullmatch(path)
    return m[1] if m else path


def under(path: str, top: str) -> bool:
    return path == top or path.startswith(top + "/")


# ---------------------------------------------------------------- names
_BAD = re.compile(r'[<>:"|?*\\\x00-\x1f\x7f]')
_DOS = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)\s*(\..*)?", re.I)


def safe(path: Any) -> bool:
    """A relative path that stays in its folder and can exist on Windows. Names from outside are never used before this."""
    if not isinstance(path, str) or not 0 < len(path) <= 240 or _BAD.search(path) or any(0xD800 <= ord(c) < 0xE000 for c in path):
        return False
    return all(p and p[0] != "." and p[-1] not in ". " and not _DOS.fullmatch(p) for p in path.split("/"))


# ---------------------------------------------------------------- things that look like keys
_LOOKS = re.compile(
    rb"(?<![A-Za-z0-9_-])(?:sk-ant-[\w-]{16,}|sk-(?=[\w-]*\d)[\w-]{20,}|AIza[\w-]{30,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|hf_[A-Za-z]{30,}|gsk_\w{30,}|xai-\w{30,}"
    rb"|xox[abeprs]-[\w-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Za-z]))"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY"
    rb"|\bBearer\s+(?=[\w.~+/-]*\d)[\w.~+/-]{20,}"
    rb"|://[^/\s:@\"'<>]+:[^/\s@\"'<>]+@")            # an address with a password in it


def has_secret(data: bytes, known: list[str] = ()) -> bool:
    return bool(_LOOKS.search(data)) or any(k.encode() in data for k in known)


def private_url(url: Any) -> bool:
    """An address that carries a password or a key."""
    try:
        u = urlsplit(str(url or ""))
        return bool(u.username or u.password or u.query)
    except ValueError:
        return True


# ---------------------------------------------------------------- settings
def settings_out(own: dict) -> dict:
    """The settings without what belongs to this computer."""
    d = _without_addresses({k: v for k, v in own.items() if k not in LOCAL_KEYS})
    for name, ids in _held(own).items():            # switched on elsewhere, waiting for a yes here: not a change by this computer
        on = ((d.get("setups") or {}).get(name) or {}).get("on")
        if isinstance(on, dict):
            for i in ids:
                on.setdefault(i, True)
    return d


def settings_in(own: dict, new: dict, known: Callable[[str], bool]) -> dict:
    """Synced settings put together with what belongs to this computer.

    A module that is new here stays off, even when another computer has switched it on. Modules are programs, so that needs a click here too.
    """
    out = {**_without_addresses(new), **{k: own[k] for k in LOCAL_KEYS if k in own}}
    for id, p in (own.get("providers") or {}).items():
        if isinstance(p, dict) and "base_url" in p:
            out.setdefault("providers", {}).setdefault(id, {})["base_url"] = p["base_url"]
    before, held = _held(own), {}
    for name, s in (out.get("setups") or {}).items():
        was = ((own.get("setups") or {}).get(name) or {}).get("on") or {}
        for id, on in list((s.get("on") or {}).items()):
            if on is True and was.get(id) is not True and (id in before.get(name, []) or not known(id)):
                del s["on"][id]
                held.setdefault(name, []).append(id)
    out["github"] = {**{k: v for k, v in (own.get("github") or {}).items() if k != "held"}, **({"held": held} if held else {})}
    return out


def _without_addresses(d: dict) -> dict:
    """A copy without the addresses of the model providers.

    They can have a password in them. And an address that comes in from outside would get the key that is saved here with the next request.
    """
    d = json.loads(json.dumps(d, default=str))
    rows = {i: {k: v for k, v in p.items() if k != "base_url"} if isinstance(p, dict) else p for i, p in (d.pop("providers", None) or {}).items()}
    rows = {i: p for i, p in rows.items() if p}
    return d | ({"providers": rows} if rows else {})


def _held(own: dict) -> dict[str, list[str]]:
    return (own.get("github") or {}).get("held") or {}


# ---------------------------------------------------------------- merging field by field
class _Missing:
    def __repr__(self) -> str:
        return "missing"


MISSING: Any = _Missing()


def merge3(base: Any, mine: Any, theirs: Any) -> Any:
    """What only one side changed is taken from there. When both changed the same field, this computer's value stays."""
    if mine == theirs or theirs == base:
        return mine
    if mine == base:
        return theirs
    if isinstance(mine, dict) and isinstance(theirs, dict):
        base = base if isinstance(base, dict) else {}
        out = {k: merge3(base.get(k, MISSING), mine.get(k, MISSING), theirs.get(k, MISSING)) for k in [*mine, *(k for k in theirs if k not in mine)]}
        return {k: v for k, v in out.items() if v is not MISSING}
    for key in ("check", "key"):                    # reports and the user's own models are lists, but every row has a name
        rows = [_by(x, key) for x in (mine, theirs)]
        if all(rows):
            return list(merge3(_by(base, key) or {}, *rows).values())
    if mine is MISSING or theirs is MISSING:        # changed on one side and deleted on the other: the change is kept
        return theirs if mine is MISSING else mine
    return mine


def _by(rows: Any, key: str) -> dict | None:
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and isinstance(r.get(key), str) for r in rows):
        return None
    out = {r[key]: r for r in rows}
    return out if len(out) == len(rows) else None


def parse(path: str, data: bytes) -> Any:
    """Raises ValueError when the file is damaged."""
    try:
        text = data.decode("utf-8")
        d = json.loads(text) if path.endswith(".json") else yaml.load(text, getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError) as e:
        raise ValueError(str(e)) from e
    if not isinstance(d, list if path.endswith("/reports.json") else dict):
        raise ValueError("not the expected kind of list")
    return d


def dump(path: str, d: Any) -> bytes:
    if path.endswith(".json"):
        return json.dumps(d, ensure_ascii=False, indent=1, default=float).encode()
    return yaml.safe_dump(d, allow_unicode=True, sort_keys=path == "settings.yaml", width=140).encode()


# ---------------------------------------------------------------- the steps of a run
# Without the conversation only what happened is left: no text of the user or the model, no thinking, no arguments and no results of tools
_STEP = ("t", "kind", "turn", "calls", "stop", "id", "name", "error", "ms", "n", "action", "title", "message", "files", "status", "outcome", "detail", "reason", "seconds", "first", "module", "cut")


def _events(raw: bytes) -> list[tuple[tuple, dict, bytes]]:
    out, seen = [], {}
    for line in raw.splitlines():
        try:
            e = json.loads(line)
            k = (float(e["t"]), str(e["kind"]), *(str(e.get(x)) for x in ("id", "n", "name", "action")))
        except (ValueError, KeyError, TypeError):   # the last line can be cut off after a crash
            continue
        seen[k] = seen.get(k, 0) + 1
        out.append(((*k, seen[k]), e, line))
    return out


def cut_events(raw: bytes) -> bytes:
    out = []
    for _, e, _ in _events(raw):
        s = {k: v for k, v in e.items() if k in _STEP}
        tr = {k: v for k, v in (e.get("tr") or {}).items() if k in s}
        if len(s) + ("tr" in e) < len(e) or len(tr) < len(e.get("tr") or {}):
            s["cut"] = True
        out.append(json.dumps({**s, **({"tr": tr} if tr else {})}, ensure_ascii=False))
    return "".join(x + "\n" for x in out).encode()


def join_events(a: bytes, b: bytes) -> bytes:
    """All steps of both files. Of the same step, the one with its text stays."""
    rows = {k: (e, line) for k, e, line in _events(a)}
    changed = False
    for k, e, line in _events(b):
        if k not in rows or (rows[k][0].get("cut") and not e.get("cut")):
            rows[k] = (e, line)
            changed = True
    return b"".join(line + b"\n" for k, (_, line) in sorted(rows.items(), key=lambda r: r[0][0])) if changed else a


# ---------------------------------------------------------------- deletions
# What can be deleted as a whole: a project, a run, a module, or one file that the user added
_ITEMS = re.compile(rf"{_P}|{_P}{_R}|modules/[a-z][a-z0-9-]{{1,40}}|library/.+\.yaml|printers/[^/]+\.yaml|tasks/.+\.yaml|{_P}/(files|made)/.+")


def grave(path: str) -> str:
    """The file that tells the other computers that something was deleted. The same thing always gets the same name."""
    return f"deleted/{re.sub(r'[^a-z0-9]+', '-', path.lower()).strip('-')[-60:].strip('-')}-{hashlib.sha1(path.encode()).hexdigest()[:8]}.yaml"


def can_delete(path: Any) -> bool:
    return safe(path) and bool(_ITEMS.fullmatch(path))

