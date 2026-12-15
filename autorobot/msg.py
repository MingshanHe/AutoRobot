"""Messages that can be shown in another language later.

`msg("Part {} is in {} pieces", pid, n)` is an ordinary English string, so it can be raised, logged or sent to a model as is.
It also remembers the template and the values. `pack()` keeps those next to the text, and the interface uses them to show the
same sentence in Japanese, Chinese or Korean. The English template is the message's ID in app/locales/*.json.

Placeholders: {} in order, {0} by position, {0|turn|turns} picks a word by number.
"""
from __future__ import annotations

import re
from typing import Any

_HOLE = re.compile(r"\{(\d*)(?:\|([^|}]*)\|([^|}]*))?\}")


def fill(template: str, args: tuple | list) -> str:
    n = iter(range(len(args)))

    def one(m: re.Match) -> str:
        i = int(m[1]) if m[1] else next(n, None)
        if i is None or i >= len(args):
            return ""
        if m[2] is None:
            return str(args[i])
        try:
            return m[2] if float(args[i]) == 1 else m[3]
        except ValueError:
            return m[3]
    return _HOLE.sub(one, template)


class Msg(str):
    key: str
    args: tuple

    def wire(self) -> dict:
        return {"k": self.key, "a": [a.wire() if isinstance(a, Msg) else a if isinstance(a, (int, float, str)) or a is None else str(a) for a in self.args]}


def msg(template: str, *args: Any) -> Msg:
    m = Msg(fill(template, args))
    m.key, m.args = template, args
    return m


def pack(x: Any) -> Any:
    """A JSON-ready copy. Next to every field that holds a Msg, `tr` says how to build it again in another language."""
    if isinstance(x, dict):
        out = {k: pack(v) for k, v in x.items()}
        tr = {k: v.wire() for k, v in x.items() if isinstance(v, Msg)}
        if tr:
            out["tr"] = {**(x.get("tr") or {}), **tr}
        return out
    if isinstance(x, (list, tuple)):
        return [pack(v) for v in x]
    return str(x) if isinstance(x, Msg) else x


def error_text(e: BaseException) -> str:
    """The message of an exception, still translatable if it was made with msg()."""
    a = e.args[0] if e.args else None
    return a if isinstance(a, Msg) else (str(e) or type(e).__name__)
