"""Look things up in the library and copy print templates into the draft. The model cannot change the library."""
from autorobot.core import draft
from autorobot.sdk import ToolContext, ToolError, tool
from autorobot.core.userlib import brief, instantiate
from autorobot.library import KINDS, LibPart, load_library
from autorobot.msg import msg

CATS = sorted({c for k in KINDS.values() for c in k["categories"]})
MAP = "; ".join(msg("{} {} ({})", k, v['title'], ", ".join(f'{c} {t}' for c, t in v['categories'].items() if c != 'other')) for k, v in KINDS.items())


def _get(id: str) -> LibPart:
    p = load_library().get(id)
    if p is None:
        raise ToolError(msg("The library has no {}. Look it up with library_search first", repr(id)))
    return p


@tool("library_search", msg("Search the library. It has three kinds: {}. Filter by words, kind or category, or leave everything out to list all. Returns the key figures for choosing a part.", MAP),
      {"query": {"type": "string"}, "kind": {"type": "string", "enum": list(KINDS)}, "category": {"type": "string", "enum": CATS}})
def library_search(ctx: ToolContext, query: str = "", kind: str | None = None, category: str | None = None):
    q, out = query.lower().split(), []
    for p in load_library().values():
        c = KINDS[p.kind]["categories"][p.category]
        text = f"{p.id} {p.title} {p.kind} {p.category} {KINDS[p.kind]['title']} {c} {p.notes} {p.spec.get('size', '')}".lower()
        if (kind and p.kind != kind) or (category and p.category != category) or not all(w in text for w in q):
            continue
        out.append({"id": p.id, "title": p.title, "kind": p.kind, "category": p.category, "about": brief(p), "dims_source": p.dims_source,
                    **({"interfaces": list(p.interfaces)} if p.interfaces else {})})
    return out


@tool("library_get", "Read everything about one entry: shape features, interface frames (z points out), screw patterns, simulation and electrical values. For a print template, its parameters and part definition.", {"id": {"type": "string"}}, ["id"])
def library_get(ctx: ToolContext, id: str):
    return _get(id).model_dump(mode="json", by_alias=True, exclude_defaults=True, exclude={"sources", "color"})


@tool("library_insert", "Copy a print template from the mechanical library into the draft as a printed part. Its parameters are added as partid_name, so you can change them with set_params or rewrite the part with put_part. Bought parts, the entries with features, are not copied: use put_instance with lib.",
      {"id": {"type": "string"}, "part_id": {"type": "string", "description": "id of the new part: letters, digits, underscore"},
       "params": {"type": "object", "additionalProperties": {"type": ["number", "string"]}, "description": "template parameters to change. Values may use parameters that the design already has"}}, ["id", "part_id"])
def library_insert(ctx: ToolContext, id: str, part_id: str, params: dict | None = None):
    if part_id in ctx.draft.get("parts", {}):
        raise ToolError(msg("The draft already has a part {}. Use another id or remove it first", part_id))
    ps, part = instantiate(_get(id), part_id, params)
    return {"params": ps, **draft.put_part(ctx, part_id, part, ps)}
