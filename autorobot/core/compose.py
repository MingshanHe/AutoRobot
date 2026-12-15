"""Putting together what the model sees at the start of a run. The Harness page shows exactly the same pieces."""
from __future__ import annotations

from dataclasses import replace

from ..msg import msg
from ..sdk import PromptContext
from .modules import Frozen, ModuleError

SUBMIT = {
    "name": "submit_design",
    "description": "Submit the current draft as a new version. Runs all checks and returns the report. Uses up one of your versions.",
    "schema": {"type": "object", "properties": {"summary": {"type": "string", "description": "what changed in this version, in one sentence"}}, "required": ["summary"], "additionalProperties": False},
}
ASK = {
    "name": "ask_user",
    "description": "Ask the user one question and wait for the answer. Only for decisions that change the design and that the task leaves open.",
    "schema": {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}, "maxItems": 3, "description": "two or three short answers to choose from"}},
               "required": ["question"], "additionalProperties": False},
}


def tokens(text: str) -> int:
    """A rough count: about four characters per token in English, about one for Chinese, Japanese and Korean."""
    wide = sum(ord(c) > 0x2E7F for c in text)
    return round((len(text) - wide) / 4 + wide)


def compose(frozen: Frozen, task: dict, rules: dict, limits: dict, printer: dict, parent: dict | None = None, feedback: str = "") -> dict:
    """{system, first, tools, pieces}. Every piece says where it comes from."""
    if not any(r["place"] == "design" for r in frozen.rows):
        raise ModuleError(msg("No design format is switched on, so there is nothing the model could build with"))
    base = PromptContext(task, rules, limits, {}, printer, parent, feedback)
    prompts = {p["module"]: p for p in frozen.prompts()}
    system, first = [], []
    for r, m, got in frozen.parts:
        if r["id"] in prompts:
            system.append({"module": r["id"], "title": m.title, "text": prompts[r["id"]]["text"], "where": "system"})
        for c in got.context:
            text = c.fn(replace(base, settings=r["settings"])).strip()
            if text:
                (system if c.where == "system" else first).append({"module": r["id"], "title": c.title, "text": text, "where": c.where})
    if not first:                       # without a context module the model sees only what the user wrote
        text = "\n\n".join(x for x in (task.get("prompt", "").strip(), feedback.strip()) if x)
        first = [{"module": "", "title": "Your message", "text": text, "where": "first"}]
    tools = [t.spec() for t, _ in frozen.tools().values()] + [SUBMIT, ASK]
    return {"system": "\n\n".join(p["text"] for p in system), "first": "\n\n".join(p["text"] for p in first), "tools": tools,
            "pieces": [*[{"module": t.module, "title": t.name, "text": f"{t.description}", "where": "tools", "schema": t.schema} for t, _ in frozen.tools().values()],
                       *[{"module": "", "title": t["name"], "text": t["description"], "where": "tools", "schema": t["schema"]} for t in (SUBMIT, ASK)], *system, *first]}
