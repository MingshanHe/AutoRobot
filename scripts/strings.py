"""Collect every sentence that people see, and compare it with the dictionaries in app/locales.

    python scripts/strings.py            what is missing or no longer used, for each language
    python scripts/strings.py --list     every sentence, one JSON string per line
    python scripts/strings.py --todo ja  the missing sentences as JSON, ready to be filled in

The English sentence is the key. Placeholders: {} in order, {0} by position, {0|turn|turns} picks a word by number.
A translation with two values or more always uses the numbered form, and it can leave out the choice between singular and plural.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "app" / "locales"
LANGUAGES = ("ja", "ko", "zh")
# Calls in Python that take text for people, and at which position or keyword
TITLES = {"msg": (0,), "Field": (1,), "F": (1,), "ActionResult": (0,), "say": (0,), "stop": (0,), "pause": (0,), "t": (0,), "_first": (2, 3, 4), "action": (1, 2), "check": (2,), "context": (1,)}
WORDS = {"title", "summary", "help", "note", "label", "text", "steps", "unit_title", "warning", "description"}
TELLS_MODEL = {"tool", "ToolError", "remind"}           # these are read by the model only
RAISES = re.compile(r"^(ValueError|\w*Error)$")
SKIP = {"autorobot/core/templates.py"}
TABLES = {"STAGES", "PLACES", "RESULTS", "_WORDS", "KINDS", "MORE", "CHECK"}              # tables of names, at the top of a file


# ---------------------------------------------------------------- JavaScript
def js_strings(src: str) -> set[str]:
    out: set[str] = set()
    for m in re.finditer(r"(?<![\w$.])(?:t|tx)\(", src):
        i, depth, first, prev = m.end(), 0, True, "("
        while i < len(src) and first:
            c = src[i]
            if c in "'\"`":
                j = i + 1
                while src[j] != c:
                    j += 2 if src[j] == "\\" else 1
                raw = src[i + 1:j]
                after = src[j + 1:j + 5].lstrip()
                if prev in "(?:" and not (c == "`" and "${" in raw) and not after.startswith(("=", "]")):
                    out.add(re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda x: chr(int(x[1][1:], 16)) if x[1][0] == "u" and len(x[1]) == 5 else {"n": "\n"}.get(x[1], x[1]), raw))
                i, prev = j + 1, "x"
                continue
            if c in "([{":
                depth += 1
            elif c in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif c == "," and depth == 0:
                first = False
            if not c.isspace():
                prev = c
            i += 1
    return {s for s in out if re.search(r"[A-Za-z]{2}", s)}


# ---------------------------------------------------------------- Python
def const(n: ast.AST | None) -> list[str]:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return [n.value]
    if isinstance(n, ast.IfExp):
        return const(n.body) + const(n.orelse)
    if isinstance(n, (ast.List, ast.Tuple)):
        return [s for e in n.elts for s in const(e)]
    if isinstance(n, ast.Dict):
        return [s for e in n.values for s in const(e)]
    if isinstance(n, ast.Subscript):                        # {"offline": "No connection"}[kind]
        return const(n.value)
    if isinstance(n, ast.BoolOp):
        return [s for e in n.values for s in const(e)]
    return []


def py_strings(src: str) -> set[str]:
    out: list[str] = []
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            name = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ""
            if name in TELLS_MODEL:
                continue
            for i in TITLES.get(name, ()):
                out += const(n.args[i]) if len(n.args) > i else []
            if name == "ask":
                out += [s for a in n.args[:2] for s in const(a)]
            if name == "append" and n.args and isinstance(n.func.value, ast.Name) and n.func.value.id in ("errors", "warns"):
                out += const(n.args[0])
            if name in ("fail", "warn", "info") and n.args:
                out += const(n.args[0])
            if RAISES.match(name) and n.args:
                out += const(n.args[0])
            if name not in ("tool",) and not name.startswith("add_"):
                for k in n.keywords:
                    if k.arg in WORDS or (k.arg in ("message", "suggest", "why", "problem", "options") and name != "Literal"):
                        out += const(k.value)
        elif isinstance(n, (ast.ListComp, ast.GeneratorExp)) and isinstance(n.elt, ast.Call) and getattr(n.elt.func, "id", "") == "t":
            out += const(n.generators[0].iter)
        elif isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value in WORDS | {"message", "suggest", "why", "problem", "caveat"}:
                    out += const(v)
                elif isinstance(k, ast.Constant) and k.value == "categories" and isinstance(v, ast.Dict):
                    out += [s for x in v.values for s in const(x)]
        elif isinstance(n, ast.Assign) and any(isinstance(x, ast.Name) and x.id in ("warning", "why", "text", "texts", "problem", "errors") or isinstance(x, ast.Attribute) and x.attr in ("problem", "why", "summary", "skip") for x in n.targets):
            out += const(n.value)
    for n in tree.body:                                     # tables of names
        for x in n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AnnAssign) else []:
            if getattr(x, "id", "") in TABLES:
                out += [c.value for c in ast.walk(n.value) if isinstance(c, ast.Constant) and isinstance(c.value, str) and c.value[:1].isupper()]
    return {s for s in out if re.search(r"[A-Za-z]{2}", s) and (" " in s or s[:1].isupper())}


# ---------------------------------------------------------------- data files
def yaml_strings(path: Path) -> set[str]:
    d = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = [d.get("title"), d.get("summary"), d.get("caveat")]
    for s in (d.get("settings") or {}).values() if path.name == "module.yaml" else []:
        out += [s.get("title"), s.get("help"), *(s.get("options") or [])]
    if path.parent.name == "tasks":
        out += [d.get("note")]
    return {s for s in out if isinstance(s, str) and re.search(r"[A-Za-z]{2}", s)}


def template_strings() -> set[str]:
    """Names of the module templates. The rest of that file is source code for the user."""
    tree = ast.parse((ROOT / "autorobot" / "core" / "templates.py").read_text(encoding="utf-8"))
    return {s for n in ast.walk(tree) if isinstance(n, ast.Dict) for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value in ("title", "summary") for s in const(v)}


def list_strings() -> set[str]:
    """Descriptive names of providers and printers. Names of products stay as they are."""
    d = yaml.safe_load((ROOT / "autorobot" / "models" / "models.yaml").read_text(encoding="utf-8"))
    out = {x[k] for x in [*d["providers"], *d["models"]] for k in ("title", "note") if x.get(k) and (k == "note" or (x.get("id") or x["key"]) in ("compatible", "ollama", "scripted"))}
    out |= {yaml.safe_load(f.read_text(encoding="utf-8"))["title"] for f in (ROOT / "printers").glob("*.yaml")}
    return {s for s in out if not s.startswith("Bambu")} | {"circle", "points", "tip", "jaw", "ground", "Standard", "Quick draft"}


def library_strings() -> set[str]:
    out = set()
    for f in (ROOT / "library").rglob("*.yaml"):
        for e in yaml.safe_load_all(f.read_text(encoding="utf-8")):
            out |= {e.get("title"), e.get("notes")} | {i.get("title") for i in (e.get("interfaces") or {}).values() if isinstance(i, dict)} | {p.get("title") for p in (e.get("params") or {}).values() if isinstance(p, dict)}
            src = e.get("source")
            out |= {s.get("what") for s in (src if isinstance(src, list) else [src]) if isinstance(s, dict)}
    return {s for s in out if isinstance(s, str) and re.search(r"[A-Za-z]{3}", s)}


def collect() -> dict[str, list[str]]:
    """Sentence -> the files it comes from."""
    where: dict[str, list[str]] = {}

    def add(strings: set[str], f: Path) -> None:
        for s in strings:
            where.setdefault(s, []).append(f.relative_to(ROOT).as_posix())
    for f in sorted((ROOT / "app" / "renderer" / "js").rglob("*.js")):
        add(js_strings(f.read_text(encoding="utf-8")), f)
    for f in [*sorted((ROOT / "autorobot").rglob("*.py")), *sorted((ROOT / "modules").rglob("*.py"))]:
        if f.relative_to(ROOT).as_posix() not in SKIP and not f.name.startswith("test_"):
            add(py_strings(f.read_text(encoding="utf-8")), f)
    add(template_strings(), ROOT / "autorobot" / "core" / "templates.py")
    add(list_strings(), ROOT / "autorobot" / "models" / "models.yaml")
    for f in [*sorted((ROOT / "modules").glob("*/module.yaml")), *sorted((ROOT / "tasks").glob("*.yaml"))]:
        add(yaml_strings(f), f)
    add(library_strings(), ROOT / "library")
    return where


# ---------------------------------------------------------------- checking a dictionary
def holes(s: str) -> set[int]:
    """Which values a template uses."""
    n, out = 0, set()
    for m in re.finditer(r"\{(\d*)(?:\|[^|}]*\|[^|}]*)?\}", s):
        if m[1]:
            out.add(int(m[1]))
        else:
            out.add(n)
            n += 1
    return out


def wrong(key: str, value: str) -> bool:
    """A translation must show every value that the English sentence shows. A choice of a word by number may be dropped.
    With two values or more it must number them, because the order of the words is rarely the same."""
    must = holes(re.sub(r"\{\d*\|[^|}]*\|[^|}]*\}", "", key))
    return not value.strip() or not must <= holes(value) <= holes(key) or value.count("{}") > 1


def load(lang: str) -> dict[str, str]:
    f = LOCALES / f"{lang}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def main() -> int:
    want = collect()
    if "--list" in sys.argv:
        for s in sorted(want):
            print(json.dumps(s, ensure_ascii=False))
        return 0
    if "--todo" in sys.argv:
        have = load(sys.argv[sys.argv.index("--todo") + 1])
        print(json.dumps({s: "" for s in sorted(want) if s not in have}, ensure_ascii=False, indent=1))
        return 0
    bad = 0
    for lang in LANGUAGES:
        have = load(lang)
        missing, unused, broken = [s for s in want if s not in have], [s for s in have if s not in want], [s for s, v in have.items() if wrong(s, v)]
        bad += len(missing) + len(broken)
        print(f"{lang}: {len(have)} sentences, {len(missing)} missing, {len(unused)} not used any more, {len(broken)} with wrong placeholders")
        for s in missing[:20]:
            print(f"  missing: {s!r}  ({want[s][0]})")
        for s in broken[:20]:
            print(f"  wrong: {s!r} -> {have[s]!r}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
