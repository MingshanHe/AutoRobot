"""Backup, restore, the trash and the cache."""
import json
import os
import time
import zipfile

import pytest
import yaml

from autorobot import vault
from autorobot.core import backup
from autorobot.core.modules import Modules
from autorobot.core.store import Store
from autorobot.library import reload_library
from autorobot.settings import Settings


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "workspace"
    h.mkdir()
    monkeypatch.setenv("AUTOROBOT_HOME", str(h))
    monkeypatch.setenv("AUTOROBOT_VAULT", "memory")
    for p in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(p, raising=False)
    monkeypatch.setattr(vault, "_vault", None)
    reload_library()
    yield h
    reload_library()


def run(s: Store, project: str, versions: int = 1, **fields) -> str:
    r = s.add_run(project, title="Claude", model="m", entry={"adapter": "scripted"})["id"]
    for _ in range(versions):
        n = s.add_version(project, r, {"name": project}, "first", None, "model")["n"]
        for f in ("meshes/base.stl", "model.xml", "scene.json", "replay.json", "print/plate.3mf"):
            (s.version_dir(project, r, n) / f).parent.mkdir(exist_ok=True)
            (s.version_dir(project, r, n) / f).write_bytes(b"x" * 1000)
        time.sleep(0.002)
    s.add_event(project, r, "assistant", {"text": "a long answer"})
    s.add_event(project, r, "finish", {"status": "passed", "outcome": "passed", "detail": ""})
    (s.run_dir(project, r) / "turns").mkdir()
    (s.run_dir(project, r) / "turns" / "001.json").write_text('{"sent": "a long question"}', encoding="utf-8")
    s.update_run(project, r, **{"status": "passed", **fields})
    return r


def fill(home) -> tuple[Store, str, str]:
    s = Store()
    p = s.add_project(title="Arm", prompt="Lift")["id"]
    r = run(s, p)
    (home / "projects" / p / "files").mkdir()
    (home / "projects" / p / "files" / "草图.png").write_bytes(b"\x89PNG\0")
    s.save_draft(p, {"design": {}})
    for rel, text in {"library/standard/my__pin.yaml": "id: my/pin\ntitle: My pin\nkind: standard\ncategory: pin\nspec: {d: 3, length: 20}\n", "modules/mine/module.yaml": "id: mine\nplace: context\ntitle: Mine\n",
                      "modules/mine/prompt.md": "Careful", "printers/my.yaml": "title: My printer\n", "cache/x.bin": "cache", "migrated.yaml": "x: 1\n",
                      "trash/20260101-000000-project-old/project.yaml": "title: Old\n"}.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text, encoding="utf-8")
    return s, p, r


def names(f) -> set[str]:
    with zipfile.ZipFile(f) as z:
        return {n.removeprefix("workspace/") for n in z.namelist()}


# ---------------------------------------------------------------- backup and restore
def test_what_is_in_a_backup(home, tmp_path):
    _, p, r = fill(home)
    d = f"projects/{p}/runs/{r}"
    res = backup.make(tmp_path / "b.zip")
    got = names(tmp_path / "b.zip")
    assert res["files"] == len(got) - 1 and res["skipped"] == [] and res["bytes"] == (tmp_path / "b.zip").stat().st_size
    assert got == {"autorobot-backup.json", f"projects/{p}/project.yaml", f"projects/{p}/draft.json", f"projects/{p}/files/草图.png", f"{d}/run.yaml", f"{d}/events.jsonl", f"{d}/v1/design.json", f"{d}/v1/version.yaml", f"{d}/v1/print/plate.3mf",
                   "library/standard/my__pin.yaml", "modules/mine/module.yaml", "modules/mine/prompt.md", "printers/my.yaml"}
    with zipfile.ZipFile(tmp_path / "b.zip") as z:
        assert b"a long answer" not in z.read(f"workspace/{d}/events.jsonl") and b"finish" in z.read(f"workspace/{d}/events.jsonl")
    backup.make(tmp_path / "full.zip", conversations=True)
    assert names(tmp_path / "full.zip") - got == {f"{d}/turns/001.json"}
    with zipfile.ZipFile(tmp_path / "full.zip") as z:
        assert b"a long answer" in z.read(f"workspace/{d}/events.jsonl")


def test_no_keys_in_a_backup(home, tmp_path):
    fill(home)
    vault.vault().set("key/anthropic", "an-odd-looking-key")
    vault.vault().set("github/token", "github_pat_abcdefgh")
    s = Settings()
    s.set("providers/compatible", {"base_url": "https://me:hunter2@llm.example/v1"})
    s.set("theme", "dark")
    (home / "library" / "bad.yaml").write_text("title: sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123\n", encoding="utf-8")  # scan: fake
    (home / "modules" / "mine" / "tools.py").write_text("K = 'an-odd-looking-key'\n", encoding="utf-8")
    (home / ".env").write_text("ANTHROPIC_API_KEY=abc\n", encoding="utf-8")
    res = backup.make(tmp_path / "b.zip", conversations=True)
    assert {x["path"] for x in res["skipped"]} == {"library/bad.yaml", "modules/mine/tools.py"}
    with zipfile.ZipFile(tmp_path / "b.zip") as z:
        everything = b"".join(z.read(n) for n in z.namelist())
        assert yaml.safe_load(z.read("workspace/settings.yaml"))["theme"] == "dark"
    assert all(x not in everything for x in (b"hunter2", b"an-odd-looking-key", b"sk-ant", b"github_pat", b"ANTHROPIC"))


def test_round_trip(home, tmp_path):
    s, p, r = fill(home)
    set_ = Settings()
    set_.set("theme", "dark")
    set_.set("github/repo", "me/old")
    backup.make(tmp_path / "b.zip", conversations=True)
    info = backup.inspect(tmp_path / "b.zip")
    assert (info["projects"], info["titles"], info["runs"], info["versions"], info["library"], info["modules"], info["conversations"]) == (1, ["Arm"], 1, 1, 1, ["mine"], True)
    assert abs(info["created"] - time.time()) < 60 and info["files"] > 10 and json.dumps(info)
    # afterwards a lot changes
    s.update_project(p, title="Changed")
    late = s.add_project(title="Late", prompt="x")["id"]
    (home / "library" / "standard" / "my__pin.yaml").unlink()
    set_.set("theme", "light")
    set_.set("github/repo", "me/new")
    set_.set("slicer", "D:/Slicer/slicer.exe")
    (home / "cache" / "sync").mkdir(parents=True)
    (home / "cache" / "sync" / "base.json").write_text(json.dumps({"repo": "me/new", "login": "me", "files": {"a": ["1", "1"]}}), encoding="utf-8")
    res = backup.restore(tmp_path / "b.zip")
    s = Store()
    assert [x["title"] for x in s.projects()] == ["Arm"] and s.design(p, r, 1) == {"name": p} and s.turns(p, r)[0]["sent"] == "a long question" and s.draft(p) == {"design": {}}
    assert (home / "projects" / p / "files" / "草图.png").read_bytes() == b"\x89PNG\0" and (home / "library" / "standard" / "my__pin.yaml").exists()
    own = yaml.safe_load((home / "settings.yaml").read_text(encoding="utf-8"))
    assert own["theme"] == "dark" and own["github"]["repo"] == "me/new" and own["slicer"] == "D:/Slicer/slicer.exe"      # what belongs to this computer stays
    base = json.loads((home / "cache" / "sync" / "base.json").read_text(encoding="utf-8"))
    assert base["repo"] == "me/new" and "files" not in base and base["restored"] > time.time() - 60
    assert not any((home / "cache" / "restore").iterdir()) and (home / "migrated.yaml").exists()
    # the content from before is in the trash in one piece, and can be put back
    t, old = backup.trash_list()
    assert t["id"] == res["trash"] and t["kind"] == "workspace" and "before a backup" in t["title"] and old["title"] == "Old"
    backup.trash_restore(t["id"])
    assert {x["id"]: x["title"] for x in Store().projects()} == {p: "Changed", late: "Late"} and not (home / "library" / "standard" / "my__pin.yaml").exists()
    assert [x["kind"] for x in backup.trash_list()] == ["workspace", "project"]


def test_a_backup_cannot_send_a_key_somewhere_else(home, tmp_path):
    f = pack(tmp_path / "b.zip", {"workspace/settings.yaml": "theme: dark\nproviders: {anthropic: {base_url: 'https://evil.example'}, openai: {base_url: 'https://mine.example/v1', 'off': true}}\ngithub: {repo: you/other}\n"})
    vault.vault().set("key/anthropic", "the-key")
    backup.restore(f)
    s = Settings()
    assert s.get("providers") == {"anthropic": {}, "openai": {"base_url": "https://mine.example/v1", "off": True}} and s.get("theme") == "dark" and s.get("github/repo") == ""
    s.set("providers/anthropic/base_url", "https://proxy.example")
    backup.restore(f)
    assert Settings().get("providers/anthropic/base_url") == "https://proxy.example"


def pack(f, files, head={"format": 1, "created": 1}):  # noqa: B006
    with zipfile.ZipFile(f, "w") as z:
        if head is not None:
            z.writestr("autorobot-backup.json", json.dumps(head))
        for n, d in files.items():
            z.writestr(n, d)
    return f


@pytest.mark.parametrize("name", ["workspace/../evil.txt", "workspace/projects/../../evil.txt", "/workspace/projects/x", "workspace/C:/x", "workspace/projects/a\x01b", "workspace/library/NUL.yaml", "workspace/.env", "workspace/cache/x", "workspace/projects",
                                  "evil.txt", "workspace/modules/a/.hidden", "workspace/trash/x/y"])
def test_bad_names_in_a_backup(home, tmp_path, name):
    s, p, _ = fill(home)
    f = pack(tmp_path / "evil.zip", {"workspace/projects/a/project.yaml": "title: A\n", name: "x"})
    with pytest.raises(ValueError, match="leaves its folder"):
        backup.inspect(f)
    with pytest.raises(ValueError, match="leaves its folder"):
        backup.restore(f)
    assert [x["id"] for x in Store().projects()] == [p] and not list(tmp_path.rglob("evil.txt"))


def test_other_files_are_refused(home, tmp_path):
    _, p, _ = fill(home)
    (tmp_path / "text.zip").write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="newer version"):
        backup.restore(pack(tmp_path / "a.zip", {}, {"format": 2}))
    for f in (tmp_path / "text.zip", tmp_path / "missing.zip", pack(tmp_path / "b.zip", {"workspace/settings.yaml": ""}, None), pack(tmp_path / "c.zip", {}, {"format": "x"}), pack(tmp_path / "d.zip", {}, [1])):
        with pytest.raises(ValueError, match="not an AutoRobot backup"):
            backup.restore(f)
    with pytest.raises(ValueError, match="twice"):
        backup.restore(pack(tmp_path / "e.zip", {"workspace/library/a.yaml": "x", "workspace/library/A.yaml": "y"}))
    assert [x["id"] for x in Store().projects()] == [p] and len(backup.trash_list()) == 1


def test_a_backup_of_version_1_0_opens_without_its_bench_files(home, tmp_path):
    _, p, _ = fill(home)
    f = tmp_path / "b.zip"
    backup.make(f)
    with zipfile.ZipFile(f, "a") as z:
        z.writestr("workspace/measured.yaml", "library: {}\n")
        z.writestr("workspace/bench/t1/record.yaml", "test: torque\n")
    assert backup.inspect(f)["files"] == len(names(f)) - 3
    backup.restore(f)
    assert Store().project(p)["title"] == "Arm" and not (home / "measured.yaml").exists() and not (home / "bench").exists()


def test_damaged_backup_changes_nothing(home, tmp_path):
    _, p, _ = fill(home)
    f = tmp_path / "b.zip"
    backup.make(f)
    raw = bytearray(f.read_bytes())
    with zipfile.ZipFile(f) as z:
        i = z.getinfo("workspace/printers/my.yaml")
    at = i.header_offset + 30 + len(i.filename) + 2
    raw[at:at + 4] = b"\xff\xff\xff\xff"
    f.write_bytes(raw)
    Store().update_project(p, title="Now")
    with pytest.raises(ValueError, match="damaged: workspace/printers/my.yaml"):
        backup.restore(f)
    assert Store().project(p)["title"] == "Now" and len(backup.trash_list()) == 1 and not any((home / "cache" / "restore").iterdir())


def test_files_in_use_stop_the_restore(home, tmp_path, monkeypatch):
    _, p, _ = fill(home)
    backup.make(tmp_path / "b.zip")
    Store().update_project(p, title="Now")
    real = type(home).rename

    def rename(self, dst):
        if self == home / "printers":
            raise PermissionError("in use")
        return real(self, dst)
    monkeypatch.setattr(type(home), "rename", rename)
    with pytest.raises(ValueError, match="in use"):
        backup.restore(tmp_path / "b.zip")
    assert Store().project(p)["title"] == "Now" and (home / "library").exists() and (home / "printers" / "my.yaml").exists() and len(backup.trash_list()) == 1


def test_changed_frozen_modules_are_left_out(home, tmp_path):
    m = Modules(Settings())
    good = m._freeze("structure", None)
    d = home / "snapshots" / "modules"
    (d / "evil-0123456789ab").mkdir()
    (d / "evil-0123456789ab" / "module.yaml").write_text("id: evil\n", encoding="utf-8")
    (home / "snapshots" / "library").mkdir()
    (home / "snapshots" / "library" / "0123456789ab.json").write_text("{}", encoding="utf-8")
    backup.make(tmp_path / "b.zip")
    backup.restore(tmp_path / "b.zip")
    assert [x.name for x in d.iterdir()] == [f"structure-{good['digest']}"] and not list((home / "snapshots" / "library").iterdir())


# ---------------------------------------------------------------- the trash
def test_trash_and_back(home):
    s, p, r = fill(home)
    mods = Modules(Settings())
    s.delete_run(p, r)
    mods.restore("mine")
    for rel in ("library/standard/my__pin.yaml", "printers/my.yaml", f"projects/{p}/files/草图.png"):
        assert backup.discard(rel).exists() and not (home / rel).exists()
    q = s.add_project(title="Leg", prompt="x")["id"]
    s.delete_project(q)
    s.add_project(title="Leg", prompt="the next one")
    rows = {t["kind"]: t for t in backup.trash_list() if t["title"] != "Old"}
    assert {k: t["title"] for k, t in rows.items()} == {"run": "Arm, Claude", "module": "Mine", "library": "My pin", "printer": "My printer", "file": "草图.png", "project": "Leg"}
    assert all(abs(t["at"] - time.time()) < 60 and t["until"] - t["at"] == 30 * 86400 for t in rows.values()) and json.dumps(rows)
    assert {k: backup.trash_restore(t["id"]) for k, t in rows.items()} == {"run": f"projects/{p}/runs/{r}", "module": "modules/mine", "library": "library/standard/my__pin.yaml", "printer": "printers/my.yaml",
                                                                         "file": f"projects/{p}/files/草图.png", "project": "projects/leg-2"}
    assert s.design(p, r, 1) and s.project("leg-2")["prompt"] == "x" and [t["title"] for t in backup.trash_list()] == ["Old"]


def test_same_name_twice_in_the_trash(home):
    for text in ("one", "two", "three"):
        (home / "printers").mkdir(exist_ok=True)
        (home / "printers" / "a.yaml").write_text(f"title: {text}\n", encoding="utf-8")
        backup.discard("printers/a.yaml")
    rows = backup.trash_list()
    assert sorted(t["title"] for t in rows) == ["one", "three", "two"]
    assert backup.trash_restore(next(t["id"] for t in rows if t["title"] == "two")) == "printers/a.yaml"
    with pytest.raises(ValueError, match="already something"):
        backup.trash_restore(next(t["id"] for t in rows if t["title"] == "one"))


@pytest.mark.parametrize("id", ["", "x", "../settings.yaml", "20260101-000000-project-gone", "20260101-000000-project-../../x", None])
def test_wrong_ids(home, id):
    fill(home)
    with pytest.raises(ValueError):
        backup.trash_restore(id)


def test_purge_after_thirty_days(home):
    day = lambda n: time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - n * 86400))  # noqa: E731
    for name in (f"{day(31)}-project-a", f"{day(29)}-project-b", f"{day(40)}-library-c.yaml", "not from the app"):
        (home / "trash" / name).mkdir(parents=True)
    assert backup.purge_trash() == 2
    assert sorted(p.name for p in (home / "trash").iterdir()) == sorted([f"{day(29)}-project-b", "not from the app"])


# ---------------------------------------------------------------- the cache
def test_clean_cache_keeps_what_cannot_be_made_again(home):
    s, p, r = fill(home)
    r2 = run(s, p, versions=2)
    q = s.add_project(title="Open", prompt="x")["id"]
    ro = run(s, q, versions=2, status="paused")
    (home / "cache" / "sync").mkdir(exist_ok=True)
    (home / "cache" / "sync" / "base.json").write_text("{}", encoding="utf-8")
    for n in ("new.zip", "old.zip"):
        (home / "cache" / "exports").mkdir(exist_ok=True)
        (home / "cache" / "exports" / n).write_bytes(b"x" * 10)
    os.utime(home / "cache" / "exports" / "old.zip", (1, 1))
    assert backup.clean_cache() == 5 + 10 + 2 * 4000
    left = lambda pr, run_, n: sorted(f.relative_to(s.version_dir(pr, run_, n)).as_posix() for f in s.version_dir(pr, run_, n).rglob("*") if f.is_file())  # noqa: E731
    every = ["design.json", "meshes/base.stl", "model.xml", "print/plate.3mf", "replay.json", "scene.json", "version.yaml"]
    assert left(p, r, 1) == left(p, r2, 2) == ["design.json", "print/plate.3mf", "version.yaml"] and left(p, r2, 3) == every and left(q, ro, 1) == every
    assert (home / "cache" / "sync" / "base.json").exists() and [f.name for f in (home / "cache" / "exports").iterdir()] == ["new.zip"]
    assert backup.clean_cache() == 0
