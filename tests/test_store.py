"""Projects, runs and versions as plain files: copy, export, import, delete, and damage after a crash."""
import json
import zipfile

import pytest
import yaml

from autorobot.core.store import Store, dump_json, is_rebuildable, merge, slug
from autorobot.msg import msg


@pytest.fixture
def store(sandbox):
    return Store()


def project(store, title="Swing link", **kw):
    return store.add_project(title=title, prompt="a link", goals=[], **kw)


def version(store, p, run, design=None, summary="v", **kw):
    return store.add_version(p, run, design or {"name": "x"}, summary, kw.pop("parent", None), kw.pop("by", "model"), **kw)


def test_slugs_and_ids_are_safe():
    assert slug("Swing Link #2!") == "swing-link-2" and slug("日本語") == "project" and len(slug("x" * 200)) <= 40
    s = Store()
    for bad in ("../x", "A", "", "a/b", "-x", "x" * 80, None):
        with pytest.raises(ValueError, match="There is no project"):
            s.dir(bad)
    for bad in ("../x", "short", "A" * 10):
        with pytest.raises(ValueError, match="There is no run"):
            s.run_dir("p", bad)


def test_projects_are_numbered_and_listed_newest_first(store):
    a, b, c = project(store), project(store), project(store, "")
    assert (a["id"], b["id"], c["id"]) == ("swing-link", "swing-link-2", "project") and c["title"] == "project"
    assert {p["id"] for p in store.projects()} == {a["id"], b["id"], c["id"]}
    assert store.project("swing-link")["prompt"] == "a link"
    with pytest.raises(ValueError, match="There is no project nope"):
        store.project("nope")


def test_update_forgets_the_translation_of_changed_fields(store):
    p = store.add_project(title="t", prompt="p", note=msg("Hello {}", 1))
    assert store.project(p["id"])["tr"] == {"note": {"k": "Hello {}", "a": [1]}}
    u = store.update_project(p["id"], note="plain")
    assert "tr" not in u and store.project(p["id"])["note"] == "plain"
    assert merge({"a": 1, "tr": {"a": {}, "b": {}}}, {"a": 2}) == {"a": 2, "tr": {"b": {}}}


def test_a_broken_project_file_is_listed_not_fatal(store):
    p = project(store)
    (store.dir("swing-link") / "project.yaml").write_text("a: [", encoding="utf-8")
    (store.dir("swing-link") / "x").mkdir()
    out = store.projects()
    assert out[0]["id"] == p["id"] and "problem" in out[0]


def test_version_numbers_count_over_the_whole_project(store):
    p = project(store)["id"]
    r1, r2 = store.add_run(p)["id"], store.add_run(p)["id"]
    ns = [version(store, p, r)["n"] for r in (r1, r2, r1, r2)]
    assert ns == [1, 2, 3, 4]
    assert [(v["run"], v["n"]) for v in store.versions(p)] == [(r1, 1), (r2, 2), (r1, 3), (r2, 4)]
    assert [v["n"] for v in store.versions(p, r2)] == [2, 4]
    store.update_version(p, r1, 3, status="pass")
    assert store.version(p, r1, 3)["status"] == "pass" and store.design(p, r1, 3) == {"name": "x"}
    with pytest.raises(ValueError, match="There is no version 9"):
        store.version(p, r1, 9)
    with pytest.raises(ValueError, match="There is no version 9"):
        store.design(p, r1, 9)


def test_runs_update_and_delete_to_the_trash(store, sandbox):
    p = project(store)["id"]
    r = store.add_run(p, model="x")
    assert r["status"] == "running" and store.run(p, r["id"])["model"] == "x"
    store.update_run(p, r["id"], status="stopped", usage={"turns": 2})
    assert store.runs(p)[0]["usage"] == {"turns": 2}
    gone = store.delete_run(p, r["id"])
    assert gone.parent == sandbox / "trash" and gone.exists() and store.runs(p) == []
    with pytest.raises(ValueError, match="There is no run"):
        store.run(p, r["id"])


def test_events_with_a_cut_off_last_line(store):
    p = project(store)["id"]
    r = store.add_run(p)["id"]
    store.add_event(p, r, "user", {"text": "hello", "note": msg("Hi {}", 1)})
    store.add_event(p, r, "assistant", {"text": "ünï"})
    f = store.run_dir(p, r) / "events.jsonl"
    with open(f, "a", encoding="utf-8") as h:
        h.write('{"t": 1, "kind": "tool_call", "na')           # the app died in the middle of the line
    ev = store.events(p, r)
    assert [e["kind"] for e in ev] == ["user", "assistant"] and ev[0]["tr"]["note"]["k"] == "Hi {}" and ev[1]["text"] == "ünï"
    store.add_event(p, r, "finish", {})
    assert [e["kind"] for e in store.events(p, r)] == ["user", "assistant", "finish"], "the next event must not stick to the cut-off line"


def test_turns_are_numbered_files(store):
    p = project(store)["id"]
    r = store.add_run(p)["id"]
    assert store.turns(p, r) == []
    for n in (1, 2, 10):
        f = store.turn_file(p, r, n)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(dump_json({"sent": [], "n_": n}), encoding="utf-8")
    assert [t["n"] for t in store.turns(p, r)] == [1, 2, 10]


def test_draft_roundtrip_and_files(store):
    p = project(store)["id"]
    assert store.draft(p) is None and store.files(p) == []
    store.save_draft(p, {"design": {"name": "d"}, "base": None})
    assert store.draft(p)["design"] == {"name": "d"}
    store.save_draft(p, None)
    assert store.draft(p) is None
    (store.dir(p) / "files").mkdir()
    (store.dir(p) / "files" / "sketch.png").write_bytes(b"x")
    (store.dir(p) / "files" / ".hidden").write_bytes(b"x")
    assert [f.name for f in store.files(p)] == ["sketch.png"]


def test_copy_starts_from_the_newest_design(store):
    p = project(store, example="swing-link")["id"]
    r = store.add_run(p)["id"]
    version(store, p, r, {"name": "one"})
    version(store, p, r, {"name": "two"})
    (store.dir(p) / "files").mkdir()
    (store.dir(p) / "files" / "a.png").write_bytes(b"png")
    c = store.copy_project(p, "My copy")
    assert c["id"] == "my-copy" and c["title"] == "My copy" and c["example"] == "swing-link" and c["created"] >= store.project(p)["created"]
    assert store.draft(c["id"]) == {"design": {"name": "two"}, "base": None, "why": "copy"} and [f.name for f in store.files(c["id"])] == ["a.png"]
    assert store.runs(c["id"]) == [], "runs are not copied"


def test_export_and_import_keep_everything_but_rebuildable_files(store, tmp_path):
    p = project(store)["id"]
    r = store.add_run(p)["id"]
    v = version(store, p, r, {"name": "x"})
    d = store.version_dir(p, r, v["n"])
    (d / "meshes").mkdir()
    (d / "meshes" / "link.stl").write_bytes(b"stl")
    (d / "replay.json").write_text("{}", encoding="utf-8")
    (d / "reports.json").write_text("[]", encoding="utf-8")
    (d / "print").mkdir()
    (d / "print" / "plate.3mf").write_bytes(b"3mf")
    store.add_event(p, r, "user", {"text": "hi"})
    out = store.export_project(p, tmp_path / "out" / "p.zip")
    names = set(zipfile.ZipFile(out).namelist())
    assert "autorobot.json" in names and f"project/runs/{r}/v1/design.json" in names and f"project/runs/{r}/events.jsonl" in names
    assert f"project/runs/{r}/v1/print/plate.3mf" in names and not any(n.endswith(("link.stl", "replay.json")) for n in names)
    got = store.import_project(out)
    assert got["id"] == "swing-link-2" and got["title"] == "Swing link"
    assert store.design(got["id"], r, 1) == {"name": "x"} and store.events(got["id"], r)[0]["text"] == "hi"
    assert store.import_project(out)["id"] == "swing-link-3"


def test_rebuildable_paths():
    yes = ("runs/r/v1/meshes/a.stl", "runs/r/v1/model.xml", "runs/r/v12/scene.json", "runs/r/v1/replay.json", "runs/r/v1/making.json")
    no = ("runs/r/v1/design.json", "runs/r/v1/meshes/sub/a.stl", "project.yaml", "files/replay.json", "runs/r/x1/model.xml", "runs/r/v1")
    from pathlib import Path
    assert all(is_rebuildable(Path(p)) for p in yes) and not any(is_rebuildable(Path(p)) for p in no)


def zip_with(path, files: dict, head=None):
    with zipfile.ZipFile(path, "w") as z:
        if head is not False:
            z.writestr("autorobot.json", json.dumps(head or {"format": 1, "project": "evil"}))
        for n, t in files.items():
            z.writestr(n, t)
    return path


@pytest.mark.parametrize("name", ["project/../escape.txt", "project/a/../../escape.txt", "project//abs.txt", "project/C:/x.txt"])
def test_import_refuses_paths_that_leave_the_folder(store, tmp_path, sandbox, name):
    z = zip_with(tmp_path / "x.zip", {"project/project.yaml": "title: x\n", name: "bad"})
    with pytest.raises(ValueError, match="leaves its folder"):
        store.import_project(z)
    assert not (store.root / "evil").exists(), "nothing stays behind"
    assert not (sandbox / "escape.txt").exists() and not (store.root / "escape.txt").exists()


def test_import_refuses_files_that_are_not_projects(store, tmp_path):
    (tmp_path / "t.zip").write_bytes(b"not a zip")
    for z, why in (((tmp_path / "t.zip"), "not an AutoRobot"), (zip_with(tmp_path / "a.zip", {}, head=False), "not an AutoRobot"), (zip_with(tmp_path / "b.zip", {"project/x.txt": "x"}), "not an AutoRobot"),
                   (zip_with(tmp_path / "c.zip", {"project/project.yaml": "x: 1"}, head={"format": 2, "project": "p"}), "newer version")):
        with pytest.raises(ValueError, match=why):
            store.import_project(z)


def test_delete_project_goes_to_the_trash(store, sandbox):
    p = project(store)["id"]
    t = store.delete_project(p)
    assert t.exists() and t.parent == sandbox / "trash" and "project-swing-link" in t.name and store.projects() == []
    p = project(store)["id"]
    assert store.delete_project(p) != t, "two deletions in one second get different names"


def test_yaml_is_read_again_only_when_the_file_changed(store):
    p = project(store)["id"]
    f = store.dir(p) / "project.yaml"
    assert store.project(p)["title"] == "Swing link"
    f.write_text(yaml.safe_dump({"title": "changed by hand and longer", "created": 1}), encoding="utf-8")
    assert store.project(p)["title"] == "changed by hand and longer"
