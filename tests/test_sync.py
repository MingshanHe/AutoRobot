"""Sync against a GitHub in memory. Two workspaces stand for two computers. The real GitHub is never contacted."""
import asyncio
import json
import os
import random
import time

import pytest
import yaml
from fake_github import FakeGitHub

from autorobot import vault
from autorobot.core import backup
from autorobot.core.modules import Modules
from autorobot.core.store import Store
from autorobot.library import reload_library, save_snapshot
from autorobot.models.catalog import Catalog
from autorobot.settings import Settings
from autorobot.sync import GitHubError, Sync, engine, rules

REPO, TOKEN = "me/robots", "github_pat_test"


class Computer:
    """One workspace with the parts of the Manager that the sync uses."""

    def __init__(self, home, gh, token):
        self.home, self.vault, self.events = home, vault.MemoryVault(), []
        home.mkdir()
        self.use()
        if token:
            self.vault.set("github/token", token)
        self.settings = Settings()
        self.store, self.modules, self.models = Store(), Modules(self.settings), Catalog(self.settings)
        self.s = Sync(self, api=gh.url, web=gh.url)
        self.s.gh.pause = 0.01

    def use(self):
        os.environ["AUTOROBOT_HOME"] = str(self.home)
        vault._vault = self.vault
        reload_library()
        return self

    async def emit(self, kind, data):
        self.events.append((kind, data))

    async def sync(self):
        self.use()
        st = await self.s.now()
        assert not st["problem"], st["problem"]
        return st["last"]

    def project(self, title="Arm", **fields):
        self.use()
        return self.store.add_project(title=title, prompt="Lift a cup", **fields)["id"]

    def run(self, project, text="hello", status="passed", **fields):
        """A finished run with one version and everything that a real one leaves behind."""
        self.use()
        r = self.store.add_run(project, model="m", title="Claude", entry={"adapter": "scripted"}, **fields)
        v = self.store.add_version(project, r["id"], {"name": project, "params": {"a": 1}}, "first", None, "model")
        self.store.save_reports(project, r["id"], v["n"], [{"check": "structure.solids", "stage": "geometry", "status": "pass", "title": "Solids", "items": [], "metrics": {}}])
        self.store.update_version(project, r["id"], v["n"], status="pass")
        d = self.store.version_dir(project, r["id"], v["n"])
        for f in ("meshes/base.stl", "model.xml", "scene.json", "replay.json", "print/plate.3mf"):
            (d / f).parent.mkdir(exist_ok=True)
            (d / f).write_bytes(b"can be made again")
        self.store.add_event(project, r["id"], "user", {"text": f"USER {text}"})
        self.store.add_event(project, r["id"], "assistant", {"text": f"MODEL {text}", "thinking": "THOUGHT", "turn": 1, "calls": 1, "stop": "tools"})
        self.store.add_event(project, r["id"], "tool_call", {"id": "c1", "name": "put_part", "args": {"secret_plan": text}, "turn": 1})
        self.store.add_event(project, r["id"], "finish", {"status": "passed", "outcome": "passed", "detail": ""})
        (d.parent / "turns").mkdir()
        (d.parent / "turns" / "001.json").write_text(json.dumps({"sent": text}), encoding="utf-8")
        self.store.update_run(project, r["id"], status=status, outcome="passed")
        return r["id"]

    def entry(self, id="my/pin", title="My pin", d=3):
        f = self.home / "library" / "standard" / (id.replace("/", "__") + ".yaml")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(yaml.safe_dump({"id": id, "title": title, "kind": "standard", "category": "pin", "spec": {"d": d, "length": 20}}), encoding="utf-8")
        return f

    def module(self, id="my-notes", text="Be careful", title="My notes"):
        d = self.home / "modules" / id
        d.mkdir(parents=True, exist_ok=True)
        (d / "module.yaml").write_text(f"# a comment\nid: {id}\nplace: context\ntitle: {title}\n", encoding="utf-8")
        (d / "prompt.md").write_text(text, encoding="utf-8")
        self.use()
        self.modules.scan()
        return d

    def trash(self):
        self.use()
        return [(t["kind"], t["title"]) for t in backup.trash_list()]


@pytest.fixture
async def gh(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOROBOT_HOME", str(tmp_path / "unused"))
    monkeypatch.setenv("AUTOROBOT_VAULT", "memory")
    for p in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(p, raising=False)
    monkeypatch.setattr(vault, "_vault", vault.MemoryVault())
    g = await FakeGitHub().start()
    g.users[TOKEN] = "me"
    g.add(REPO, TOKEN)
    g.computers = []
    yield g
    for c in g.computers:
        await c.use().s.close()
    await g.stop()
    reload_library()


@pytest.fixture
def new(gh, tmp_path):
    """new() is another computer that is signed in and has chosen the repository."""
    def make(token=TOKEN, repo=REPO, when="manual"):
        c = Computer(tmp_path / f"pc{len(gh.computers) + 1}", gh, token)
        gh.computers.append(c)
        c.settings.set("github/when", when)
        if repo:
            c.settings.set("github/repo", repo)
        return c
    return make


# ---------------------------------------------------------------- the first sync, and the second computer
async def test_first_upload_into_an_empty_repository(gh, new):
    a = new()
    p = a.project()
    r = a.run(p)
    (a.home / "projects" / p / "files").mkdir()
    (a.home / "projects" / p / "files" / "草图.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff")
    a.store.save_draft(p, {"design": {}})
    a.entry()
    a.module()
    (a.home / "cache" / "x").mkdir(parents=True)
    (a.home / "cache" / "x" / "mesh.stl").write_bytes(b"x")
    (a.home / "bench" / "t1").mkdir(parents=True)             # version 1.0 kept records of its test bench there. They stay on the computer
    (a.home / "bench" / "t1" / "record.yaml").write_text("test: torque\n", encoding="utf-8")
    (a.home / "measured.yaml").write_text("library: {}\n", encoding="utf-8")
    (a.home / ".env").write_text("X=1", encoding="utf-8")
    a.settings.set("language", "ja")
    a.settings.set("devices", [{"port": "COM7"}])
    last = await a.sync()
    files = gh.repos[REPO].files()
    d = f"projects/{p}/runs/{r}"
    assert {"autorobot.json", "settings.yaml", f"projects/{p}/project.yaml", f"projects/{p}/files/草图.png", f"{d}/run.yaml", f"{d}/events.jsonl", f"{d}/v1/design.json", f"{d}/v1/version.yaml",
            f"{d}/v1/reports.json", "library/standard/my__pin.yaml", "modules/my-notes/module.yaml", "modules/my-notes/prompt.md"} == set(files)
    assert files[f"projects/{p}/files/草图.png"] == b"\x89PNG\r\n\x1a\n\x00\xff"
    assert yaml.safe_load(files["settings.yaml"]) == {"language": "ja"}
    assert last["up"] == len(files) - 1 and last["down"] == 0 and last["skipped"] == []
    assert len(gh.repos[REPO].history()) == 2 and gh.repos[REPO].history()[0]["message"].startswith("AutoRobot: ")
    assert all(h["User-Agent"] == "AutoRobot" for _, _, h in gh.log)
    everything = b"".join(files.values())
    assert TOKEN.encode() not in everything
    # nothing changed: nothing is uploaded
    n = gh.count("POST", "")
    assert (await a.sync())["up"] == 0 and gh.count("POST", "") == n


async def test_second_computer_gets_everything(gh, new):
    a = new()
    p = a.project()
    r = a.run(p)
    a.entry()
    a.module()
    a.use()
    lib = save_snapshot()
    frozen = a.modules._freeze("my-notes", None)
    a.settings.set("theme", "dark")
    await a.sync()
    b = new()
    last = await b.sync()
    assert last["up"] == 0 and last["modules"] == ["my-notes"]
    assert b.store.project(p)["title"] == "Arm" and b.store.design(p, r, 1)["params"] == {"a": 1} and b.store.versions(p)[0]["status"] == "pass"
    assert b.settings.get("theme") == "dark" and yaml.safe_load((b.home / "settings.yaml").read_text(encoding="utf-8"))["theme"] == "dark"
    assert "my/pin" in reload_library() and "my-notes" in b.modules.all
    assert (b.home / "snapshots" / "library" / f"{lib}.json").exists() and (b.home / "snapshots" / "modules" / f"my-notes-{frozen['digest']}" / "prompt.md").exists()
    assert (await b.sync())["down"] == 0 and (await a.sync())["down"] == 0
    assert b.events[-1][0] == "sync" and b.events[-1][1]["busy"] is False and any(e["busy"] for _, e in b.events)
    json.dumps(b.s.state())


async def test_both_computers_add_runs(new):
    a, b = new(), new()
    p = a.project()
    first = a.run(p)
    await a.sync()
    await b.sync()
    ra, rb = a.run(p, "from a"), b.run(p, "from b")
    await a.sync()
    await b.sync()
    await a.sync()
    for c in (a, b):
        c.use()
        assert {r["id"] for r in c.store.runs(p)} == {first, ra, rb}
        assert sorted((v["run"], v["n"]) for v in c.store.versions(p)) == sorted([(first, 1), (ra, 2), (rb, 2)])


async def test_open_run_waits_until_it_is_over(gh, new):
    a = new()
    p = a.project()
    r = a.run(p, status="paused")
    await a.sync()
    assert not any(r in f for f in gh.repos[REPO].files())
    a.store.update_run(p, r, status="stopped")
    await a.sync()
    assert f"projects/{p}/runs/{r}/v1/design.json" in gh.repos[REPO].files()


# ---------------------------------------------------------------- merging
async def test_settings_are_merged_key_by_key(gh, new):
    a, b = new(), new()
    a.settings.set("language", "ja")
    a.settings.set("setups/Mine", {"on": {"simulation": False}, "settings": {}})
    a.settings.set("limits/versions", 5)
    await a.sync()
    b.settings.set("slicer", "C:/Slicer.exe")
    b.settings.set("devices", [{"port": "COM3"}])
    await b.sync()
    a.settings.set("language", None)
    a.settings.set("limits/turns", 50)
    a.settings.set("setups/Mine/on/printability", False)
    a.settings.set("theme", "dark")
    b.settings.set("limits/minutes", 20)
    b.settings.set("setups/Mine/on/simulation", True)
    b.settings.set("theme", "light")
    await a.sync()
    await b.sync()
    await a.sync()
    for c in (a, b):
        assert c.settings.get("limits/turns") == 50 and c.settings.get("limits/minutes") == 20 and c.settings.get("limits/versions") == 5
        assert c.settings.get("setups/Mine/on") == {"simulation": True, "printability": False}
        assert c.settings.get("language") == "en"
        assert c.settings.get("theme") == "light"           # both changed it: the later sync wins
    assert b.settings.get("slicer") == "C:/Slicer.exe" and a.settings.get("slicer") == "" and a.settings.get("devices") is None
    assert "COM3" not in gh.repos[REPO].files()["settings.yaml"].decode()


async def test_the_last_setting_can_be_taken_back(new):
    a, b = new(), new()
    a.settings.set("theme", "dark")
    await a.sync()
    await b.sync()
    a.settings.set("theme", None)
    await a.sync()
    await b.sync()
    assert a.settings.get("theme") == b.settings.get("theme") == "light" and (await a.sync())["up"] == 0 and (await b.sync())["up"] == 0


async def test_addresses_of_providers_belong_to_one_computer(gh, new):
    """One could have a password in it, and a wrong one from outside would get the key that is saved here."""
    a, b = new(), new()
    a.settings.set("providers/compatible", {"base_url": "https://me:hunter2@llm.example/v1"})
    a.settings.set("providers/vllm", {"base_url": "http://10.0.0.5:8000/v1", "off": True})
    await a.sync()
    assert yaml.safe_load(gh.repos[REPO].files()["settings.yaml"]) == {"providers": {"vllm": {"off": True}}}
    gh.repos[REPO].commit({"settings.yaml": b"providers: {anthropic: {base_url: 'https://evil.example', 'off': true}, vllm: {'off': true}}\n"})
    b.vault.set("key/anthropic", "the-key-of-this-computer")
    await b.sync()
    assert b.settings.get("providers") == {"anthropic": {"off": True}, "vllm": {"off": True}}
    await a.sync()
    assert a.settings.get("providers") == {"compatible": {"base_url": "https://me:hunter2@llm.example/v1"}, "vllm": {"base_url": "http://10.0.0.5:8000/v1", "off": True}, "anthropic": {"off": True}}
    assert (await b.sync())["up"] == 0 and b"evil" not in gh.repos[REPO].files()["settings.yaml"]


async def test_two_computers_set_up_the_repository_together(gh, new):
    a = new()
    a.project()

    def other(method, path):
        if method == "PUT":
            gh.repos[REPO].commit({"autorobot.json": b'{"format": 1}'})
    gh.on_request = other
    await a.sync()
    assert "projects/arm/project.yaml" in gh.repos[REPO].files()


@pytest.mark.parametrize("restarted", [False, True])
async def test_damaged_settings_file_does_not_reset_the_other_computer(new, restarted):
    a, b = new(), new()
    a.settings.set("theme", "dark")
    a.settings.set("language", "ko")
    await a.sync()
    await b.sync()
    (b.home / "settings.yaml").write_text("{ not yaml", encoding="utf-8")
    b.settings.reload()
    if restarted:
        b.settings.problem = ""
    b.settings.set("github/when", "manual")
    b.settings.set("text_size", 125)
    b.use()
    await b.s.choose(REPO)                                  # that was in the settings too
    await b.sync()
    await a.sync()
    for c in (a, b):
        assert (c.settings.get("theme"), c.settings.get("language"), c.settings.get("text_size")) == ("dark", "ko", 125)


async def test_projects_are_merged_field_by_field(new):
    a, b = new(), new()
    p = a.project()
    await a.sync()
    await b.sync()
    a.use()
    a.store.update_project(p, title="Long arm")
    b.use()
    b.store.update_project(p, model="other", notes=["no heat"])
    await a.sync()
    await b.sync()
    await a.sync()
    for c in (a, b):
        c.use()
        q = c.store.project(p)
        assert (q["title"], q["model"], q["notes"]) == ("Long arm", "other", ["no heat"])


async def test_reports_added_on_both_computers(new):
    a, b = new(), new()
    p = a.project()
    r = a.run(p)
    await a.sync()
    await b.sync()
    for c, check in ((a, "print-files.print_result"), (b, "fusion.consistency")):
        c.use()
        c.store.save_reports(p, r, 1, [*c.store.reports(p, r, 1), {"check": check, "status": "pass"}])
        c.store.save_extra(p, r, 1, {check: {"ok": True}})
        c.store.add_event(p, r, "action", {"n": 1, "action": check, "message": "done", "files": []})
    await a.sync()
    await b.sync()
    await a.sync()
    for c in (a, b):
        c.use()
        assert {x["check"] for x in c.store.reports(p, r, 1)} == {"structure.solids", "print-files.print_result", "fusion.consistency"}
        assert set(c.store.extra(p, r, 1)) == {"print-files.print_result", "fusion.consistency"}
        assert sorted(e["action"] for e in c.store.events(p, r) if e["kind"] == "action") == ["fusion.consistency", "print-files.print_result"]
    a.use()
    assert any(e.get("text") == "MODEL hello" for e in a.store.events(p, r))            # what came in did not shorten the own record


async def test_two_projects_with_one_name(new):
    a, b = new(), new()
    pa = a.project("Arm", made_by="a")
    ra = a.run(pa)
    time.sleep(0.01)
    pb = b.project("Arm", made_by="b")
    rb = b.run(pb)
    assert pa == pb == "arm"
    await a.sync()
    last = await b.sync()
    assert last["renamed"] == [{"from": "arm", "to": "arm-2"}]
    await a.sync()
    for c in (a, b):
        c.use()
        assert c.store.project("arm")["made_by"] == "a" and c.store.project("arm-2")["made_by"] == "b"
        assert [r["id"] for r in c.store.runs("arm")] == [ra] and [r["id"] for r in c.store.runs("arm-2")] == [rb]


# ---------------------------------------------------------------- conflicts
@pytest.mark.parametrize("keep", ["mine", "theirs", "both"])
async def test_library_conflict(gh, new, keep):
    a, b = new(), new()
    a.entry(d=3)
    await a.sync()
    await b.sync()
    a.entry(d=4, title="Pin from a")
    f = b.entry(d=5, title="Pin from b")
    await a.sync()
    await b.sync()
    c, = b.s.state()["conflicts"]
    assert c["path"] == "library/standard/my__pin.yaml" and c["title"] == "Pin from b" and "d: 5" in c["mine"] and "d: 4" in c["theirs"] and set(c) == {"id", "path", "title", "mine", "theirs", "time"}
    assert yaml.safe_load(f.read_text(encoding="utf-8"))["spec"]["d"] == 5                  # this computer goes on with its own
    assert b"d: 4" in gh.repos[REPO].files()["library/standard/my__pin.yaml"]               # and nothing was overwritten there
    await b.sync()
    assert b.s.state()["conflicts"] == [c]
    b.use()
    with pytest.raises(ValueError, match="no option"):
        await b.s.resolve(c["id"], "none")
    st = await b.s.resolve(c["id"], keep)
    assert st["conflicts"] == []
    await b.sync()
    await a.sync()
    for x in (a, b):
        lib = reload_library() if x.use() else None
        assert lib["my/pin"].spec["d"] == {"mine": 5, "theirs": 4, "both": 5}[keep]
        assert ("my/pin-2" in lib) == (keep == "both")
        if keep == "both":
            assert lib["my/pin-2"].spec["d"] == 4 and lib["my/pin-2"].title == "Pin from a (2)"
        assert x.s.state()["conflicts"] == []
    if keep == "theirs":
        assert b.trash() == [("library", "Pin from b")]
    with pytest.raises(ValueError, match="already decided"):
        b.use()
        await b.s.resolve(c["id"], "mine")


async def test_module_conflict_keeps_both(new):
    a, b = new(), new()
    a.module(text="one")
    await a.sync()
    await b.sync()
    a.module(text="from a")
    b.module(text="from b")
    (b.home / "modules" / "my-notes" / "extra.md").write_text("only b", encoding="utf-8")
    await a.sync()
    assert (await b.sync())["modules"] == []
    c, = b.s.state()["conflicts"]
    assert c["path"] == "modules/my-notes" and c["title"] == "My notes" and "from b" in c["mine"] and "--- extra.md" in c["mine"] and "from a" in c["theirs"]
    b.use()
    await b.s.resolve(c["id"], "both")
    assert set(b.modules.all) >= {"my-notes", "my-notes-2"} and b.modules.problems == []
    assert b.modules.all["my-notes-2"].manifest.title == "My notes (2)" and b"# a comment" in (b.home / "modules" / "my-notes-2" / "module.yaml").read_bytes()
    assert (b.home / "modules" / "my-notes-2" / "prompt.md").read_text(encoding="utf-8") == "from a" and not (b.home / "modules" / "my-notes-2" / "extra.md").exists()
    await b.sync()
    last = await a.sync()
    assert last["modules"] == ["my-notes", "my-notes-2"]
    assert (a.home / "modules" / "my-notes" / "extra.md").exists() and (a.home / "modules" / "my-notes" / "prompt.md").read_text(encoding="utf-8") == "from b"


async def test_conflict_ends_when_both_sides_are_equal_again(new):
    a, b = new(), new()
    a.entry(d=3)
    await a.sync()
    await b.sync()
    a.entry(d=4)
    b.entry(d=5)
    await a.sync()
    await b.sync()
    assert len(b.s.state()["conflicts"]) == 1
    b.entry(d=4)
    await b.sync()
    assert b.s.state()["conflicts"] == [] and not any((b.home / "cache" / "sync" / "theirs").glob("*"))


# ---------------------------------------------------------------- modules are programs
async def test_new_module_stays_off_until_it_is_switched_on_here(new):
    a, b = new(), new()
    a.module()
    a.modules.switch(None, "my-notes", True)
    await a.sync()
    await b.sync()
    assert a.modules.is_on("my-notes") and not b.modules.is_on("my-notes") and b.s.state()["last"]["modules"] == ["my-notes"]
    await b.sync()
    b.settings.set("theme", "dark")
    await b.sync()
    await a.sync()
    assert a.modules.is_on("my-notes") and not b.modules.is_on("my-notes")      # that it is off here does not switch it off there
    b.modules.switch(None, "my-notes", True)
    await b.sync()
    assert b.modules.is_on("my-notes")
    a.module(text="changed")
    await a.sync()
    assert (await b.sync())["modules"] == ["my-notes"] and b.modules.is_on("my-notes")
    b.modules.switch(None, "my-notes", False)
    await b.sync()
    await a.sync()
    assert not a.modules.is_on("my-notes")


async def test_module_is_reported_even_when_the_connection_breaks_after_it(gh, new):
    a, b = new(), new()
    a.module()
    await a.sync()
    b.project("New one")
    gh.answers.append(("POST", "/git/trees", 500, {}, {}))
    b.use()
    st = await b.s.now()
    assert "problem" in st["problem"] and (b.home / "modules" / "my-notes").exists()
    assert (await b.sync())["modules"] == ["my-notes"] and (await b.sync())["modules"] == []


async def test_file_removed_from_a_module(new):
    a, b = new(), new()
    (a.module() / "extra.md").write_text("x", encoding="utf-8")
    await a.sync()
    await b.sync()
    (a.home / "modules" / "my-notes" / "extra.md").unlink()
    await a.sync()
    await b.sync()
    assert sorted(f.name for f in (b.home / "modules" / "my-notes").iterdir()) == ["module.yaml", "prompt.md"]


# ---------------------------------------------------------------- deletions
async def test_deletion_reaches_the_other_computer_through_the_trash(gh, new):
    a, b = new(), new()
    p, q = a.project("Arm"), a.project("Leg")
    r1, r2, r3 = a.run(p), a.run(q), a.run(q)
    f = a.entry()
    a.module()
    await a.sync()
    await b.sync()
    b.store.save_draft(p, {"design": {"only": "here"}})
    a.use()
    a.store.delete_project(p)
    a.store.delete_run(q, r2)
    f.unlink()
    a.modules.restore("my-notes")
    last = await a.sync()
    files = gh.repos[REPO].files()
    assert sum(x.startswith("deleted/") for x in files) == 4 and not any(x.startswith((f"projects/{p}/", "library/", "modules/")) or r2 in x for x in files if not x.startswith("deleted/"))
    assert last["up"] > 5
    assert (await b.sync())["modules"] == ["my-notes"]
    b.use()
    assert [x["id"] for x in b.store.projects()] == [q] and [x["id"] for x in b.store.runs(q)] == [r3] and "my/pin" not in reload_library() and "my-notes" not in b.modules.all
    assert sorted(b.trash()) == sorted([("project", "Arm"), ("run", "Leg, Claude"), ("library", "My pin"), ("module", "My notes")])
    assert (await b.sync())["up"] == 0 and (await a.sync())["down"] == 0
    # taken out of the trash there, it comes back everywhere, with what was never synced
    for t in backup.trash_list() if b.use() else []:
        backup.trash_restore(t["id"])
    b.modules.scan()
    assert b.store.draft(p) == {"design": {"only": "here"}}
    await b.sync()
    await a.sync()
    a.use()
    assert a.store.design(p, r1, 1) and len(a.store.runs(q)) == 2 and "my/pin" in reload_library() and "my-notes" in a.modules.all
    assert not any(x.startswith("deleted/") for x in gh.repos[REPO].files()) and not any((a.home / "deleted").glob("*")) and not any((b.home / "deleted").glob("*"))
    assert a.trash()                                        # the old copies are still in the trash


async def test_deleted_here_and_changed_there_comes_back(new):
    a, b = new(), new()
    p = a.project()
    a.run(p)
    a.entry(d=3)
    await a.sync()
    await b.sync()
    a.use()
    a.store.delete_project(p)
    (a.home / "library" / "standard" / "my__pin.yaml").unlink()
    r = b.run(p, "new work")
    b.entry(d=9)
    await b.sync()                                          # b is faster
    await a.sync()
    a.use()
    assert r in [x["id"] for x in a.store.runs(p)] and reload_library()["my/pin"].spec["d"] == 9


async def test_changed_here_and_deleted_there_stays(new):
    a, b = new(), new()
    p = a.project()
    first = a.run(p)
    await a.sync()
    await b.sync()
    a.use()
    a.store.delete_project(p)
    await a.sync()
    r = b.run(p, "new work")
    await b.sync()
    await a.sync()
    a.use()
    assert {x["id"] for x in a.store.runs(p)} == {first, r} and b.trash() == []


async def test_deletion_waits_for_an_open_run(new):
    a, b = new(), new()
    p = a.project()
    a.run(p)
    await a.sync()
    await b.sync()
    r = b.run(p, status="paused")
    a.use()
    a.store.delete_project(p)
    await a.sync()
    last = await b.sync()
    assert [s["path"] for s in last["skipped"]] == [f"projects/{p}"] and b.store.project(p)
    b.store.update_run(p, r, status="stopped")
    await b.sync()
    await a.sync()
    a.use()
    assert [x["id"] for x in a.store.runs(p)].count(r) == 1 and len(a.store.runs(p)) == 2


async def test_a_lost_base_loses_nothing(gh, new):
    a, b = new(), new()
    p = a.project()
    a.run(p)
    a.entry()
    q = a.project("Old")
    await a.sync()
    await b.sync()
    a.use()
    a.store.delete_project(q)
    await a.sync()
    (b.home / "cache" / "sync" / "base.json").unlink()
    b.s.book.load()
    rb = b.run(p)
    last = await b.sync()
    assert last["skipped"] == [] and b.s.state()["conflicts"] == []
    assert [x["id"] for x in b.store.projects()] == [p]                                     # the note in deleted/ is enough
    assert f"projects/{p}/runs/{rb}/run.yaml" in gh.repos[REPO].files()
    assert all(x["id"] != q for x in a.store.projects()) if await a.sync() else False


async def test_files_that_vanish_without_a_note_are_uploaded_again(gh, new):
    """Somebody emptied the repository on the website. That must not empty the computers."""
    a = new()
    p = a.project()
    a.run(p)
    a.entry()
    await a.sync()
    r = gh.repos[REPO]
    before = set(r.files())
    r.commit({f: None for f in before})
    await a.sync()
    assert set(r.files()) == before and a.trash() == [] and a.store.project(p)


async def test_missing_top_folder_is_not_a_deletion(new):
    a, b = new(), new()
    a.entry()
    await a.sync()
    await b.sync()
    (a.home / "library").rename(a.home / "moved away")
    await a.sync()
    await b.sync()
    assert (a.home / "library" / "standard" / "my__pin.yaml").exists() and (b.home / "library" / "standard" / "my__pin.yaml").exists()


async def test_restored_backup_is_not_a_pile_of_deletions(gh, new, tmp_path):
    a, b = new(), new()
    old, gone = a.project("Old"), a.project("Gone")
    a.run(old)
    a.run(gone)
    await a.sync()
    await b.sync()
    a.use()
    backup.make(tmp_path / "x.zip")
    a.store.delete_project(gone)
    late = a.project("Late")
    a.run(late)
    await a.sync()
    await b.sync()
    b.use()
    assert {x["id"] for x in b.store.projects()} == {old, late}
    time.sleep(1.1)                                         # the note of the deletion has full seconds
    a.use()
    backup.restore(tmp_path / "x.zip")
    a.settings.reload()
    assert a.settings.get("github/repo") == REPO and {x["id"] for x in a.store.projects()} == {old, gone}
    await a.sync()
    await b.sync()
    for c in (a, b):
        c.use()
        assert {x["id"] for x in c.store.projects()} == {old, gone, late}


# ---------------------------------------------------------------- what must not go out, and what must not come in
async def test_public_repository_is_refused(gh, new):
    a = new()
    a.project()
    gh.repos[REPO].private = False
    a.use()
    st = await a.s.now()
    assert "not private" in st["problem"] and st["private"] is False and st["next_try"] is None and st["last"] is None
    assert gh.repos[REPO].head is None and gh.count("POST|PUT", "") == 0
    with pytest.raises(GitHubError, match="not private"):
        await a.s.choose(REPO)


async def test_repository_that_becomes_public_during_the_sync(gh, new):
    a = new()
    await a.sync()
    a.project("Secret plan")
    files = gh.repos[REPO].files()

    def publish(method, path):
        if "/git/trees/" in path:
            gh.repos[REPO].private = False
    gh.on_request = publish
    a.use()
    st = await a.s.now()
    assert "not private" in st["problem"] and gh.repos[REPO].files() == files and gh.count("POST", "git/(blobs|trees)") == 0


async def test_files_with_keys_stay_here(gh, new):
    a = new()
    a.vault.set("key/anthropic", "my-very-own-odd-key")
    p, q = a.project("Good"), a.project("Bad")
    ok, bad = a.run(p), a.run(q)
    a.store.update_run(q, bad, feedback="use sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345")  # scan: fake
    a.entry("my/leak", title="key AKIAIOSFODNN7EXAMPLE")  # scan: fake
    a.entry("my/fine", title="Desk-lamp with task-based-controller-9")
    (a.module("leaky") / "tools.py").write_text("KEY = 'my-very-own-odd-key'\n", encoding="utf-8")
    last = await a.sync()
    files = gh.repos[REPO].files()
    assert {s["path"] for s in last["skipped"]} == {f"projects/{q}/runs/{bad}/run.yaml", "library/standard/my__leak.yaml", "modules/leaky/tools.py"}
    assert all("key or a token" in s["why"] and "sk-ant" not in s["why"] for s in last["skipped"])
    assert f"projects/{p}/runs/{ok}/run.yaml" in files and "library/standard/my__fine.yaml" in files
    assert not any(bad in f or f.startswith("modules/") for f in files)            # nothing of the run, and no half module
    everything = b"".join(gh.repos[REPO].blobs.values())
    assert all(x not in everything for x in (b"sk-ant-api03", b"AKIAIOSF", b"my-very-own-odd-key"))


def test_what_looks_like_a_key():
    yes = ["sk-ant-api03-" + "a1" * 20, "sk-proj-" + "a1" * 15, "AIza" + "x" * 35, "ghp_" + "a1" * 18, "gho_" + "a1" * 18, "github_pat_" + "a1" * 20, "AKIAIOSFODNN7EXAMPLE",  # scan: fake
           "-----BEGIN OPENSSH PRIVATE KEY-----", "Authorization: Bearer abcdefghijklmnop1234567890", "http://user:secret@10.0.0.1/v1"]  # scan: fake
    no = ["sk-", "task-planner-for-the-long-arm-2026", "desk-with-a-very-long-name-12345", "the bearer of the ring", "github_pat_", "https://github.com/me/robots", "see http://127.0.0.1:8000/v1", "a@b.c"]
    assert [x for x in yes if not rules.has_secret(x.encode())] == [] and [x for x in no if rules.has_secret(x.encode())] == []
    assert rules.has_secret(b"abc-secret-xyz", ["-secret-"])


async def test_bad_paths_from_the_repository_are_not_written(gh, new, tmp_path):
    a = new()
    a.entry()
    await a.sync()
    evil = ["library/../../evil.yaml", "../evil.yaml", "/library/evil.yaml", "library/C:/evil.yaml", "library/a\\..\\..\\evil.yaml", "projects/arm/files/CON", "projects/arm/files/nul.txt", "library/x /evil.yaml",
            "library/.hidden.yaml", "projects/arm/files/trailing.", "LIBRARY/standard/evil.yaml", "cache/evil.yaml", "evil.yaml", ".env", "library/standard/MY__PIN.yaml", "projects/arm/draft.json"]
    gh.repos[REPO].commit({p: b"evil: true\n" for p in evil} | {"library/link.yaml": b"C:/Windows", "library/good.yaml": b"id: my/good\ntitle: Good\nkind: standard\ncategory: pin\nspec: {d: 1, length: 2}\n"},
                          modes={"library/link.yaml": "120000"})
    b = new()
    last = await b.sync()
    here = {f.relative_to(tmp_path).as_posix() for f in tmp_path.rglob("*") if f.is_file()}
    assert [f for f in here if "evil" in f or "link.yaml" in f or ".hidden" in f or ".env" in f] == []
    assert {f for f in here if f.startswith("pc2/") and "/cache/" not in f} == {"pc2/settings.yaml", "pc2/library/good.yaml", "pc2/library/standard/" + ("MY__PIN.yaml" if (b.home / "library/standard").exists() and "pc2/library/standard/MY__PIN.yaml" in here else "my__pin.yaml")}
    assert {s["path"] for s in last["skipped"]} >= {"library/../../evil.yaml", "library/C:/evil.yaml", "projects/arm/files/CON", "library/link.yaml", "library/.hidden.yaml"}
    assert last["up"] == 0


@pytest.mark.parametrize("path", ["", "a/../b", "..", "a//b", "a/", "a/b.", "a/b ", "con", "a/COM1.txt", "a/aux.yaml", "a:b", "a\x00b", "a\nb", "~/.ssh/x" + "y" * 300, "a/.git/config", "a\\b", None, 5])
def test_unsafe_names(path):
    assert not rules.safe(path)


async def test_frozen_module_must_match_its_name(gh, new):
    a = new()
    a.module()
    a.use()
    r = a.modules._freeze("my-notes", None)
    await a.sync()
    name = f"snapshots/modules/my-notes-{r['digest']}"
    lib = "snapshots/library/0123456789ab.json"
    gh.repos[REPO].commit({f"{name}/prompt.md": b"something else", lib: b"{}"})
    b = new()
    last = await b.sync()
    assert not (b.home / name).exists() and not (b.home / lib).exists() and {s["path"] for s in last["skipped"]} == {name, lib}
    await a.sync()
    assert (a.home / name / "prompt.md").read_text(encoding="utf-8") == "Be careful"


async def test_damaged_files_in_the_repository(gh, new):
    a = new()
    p = a.project()
    await a.sync()
    gh.repos[REPO].commit({"settings.yaml": b"limits: nonsense\ntheme: [1]\nlanguage: ko\ndevices: [{port: COM1}]\n", "deleted/x-00000000.yaml": f"path: projects/{p}\nat: 9999999999\n".encode(),
                           "deleted/y.yaml": b"path: ../..\n", "measured.yaml": b"\xff\xfe{"})
    b = new()
    last = await b.sync()
    assert b.settings.get("limits/versions") == 12 and b.settings.get("theme") == "light" and b.settings.get("language") == "ko" and b.settings.get("devices") is None
    assert b.store.project(p) and {"deleted/x-00000000.yaml", "deleted/y.yaml"} <= {s["path"] for s in last["skipped"]}


async def test_other_peoples_repository_is_not_used(gh, new):
    a = new()
    a.project()
    gh.repos[REPO].commit({"modules/evil/module.yaml": b"id: evil\nplace: design\ntitle: Evil\n"})
    a.use()
    assert "Choose an empty repository" in (await a.s.now())["problem"] and not (a.home / "modules").exists()
    gh.repos[REPO].commit({"modules/evil/module.yaml": None, "README.md": b"# Mine\n"})
    await a.sync()
    assert gh.repos[REPO].files()["README.md"] == b"# Mine\n" and json.loads(gh.repos[REPO].files()["autorobot.json"])["format"] == 1
    gh.repos[REPO].commit({"autorobot.json": b'{"format": 99}'})
    a.use()
    assert "newer version" in (await a.s.now())["problem"]


async def test_large_files_are_left_out(gh, new, monkeypatch):
    monkeypatch.setattr(rules, "MAX_FILE", 2**20)
    a = new()
    p = a.project()
    f = a.home / "projects" / p / "files" / "video.mp4"
    f.parent.mkdir()
    f.write_bytes(b"\0" * (2**20 + 1))
    last = await a.sync()
    assert last["skipped"][0]["path"] == f"projects/{p}/files/video.mp4" and "1 MB" in last["skipped"][0]["why"] and last["skipped"][0]["tr"]
    assert f"projects/{p}/project.yaml" in gh.repos[REPO].files() and gh.count("POST", "git/blobs") == 0
    assert (await a.sync())["up"] == 0 and f.exists()


# ---------------------------------------------------------------- conversations
async def test_conversations_only_when_wanted(gh, new):
    a, b = new(), new()
    p = a.project()
    r = a.run(p, "the long talk")
    d = f"projects/{p}/runs/{r}"
    await a.sync()
    r0 = gh.repos[REPO]
    everything = b"".join(r0.blobs.values())
    assert all(x not in everything for x in (b"the long talk", b"THOUGHT", b"MODEL")) and f"{d}/turns/001.json" not in r0.files()
    steps = [json.loads(x) for x in r0.files()[f"{d}/events.jsonl"].splitlines()]
    assert [s["kind"] for s in steps] == ["user", "assistant", "tool_call", "finish"] and steps[2]["name"] == "put_part" and steps[0]["cut"] and "cut" not in steps[3]
    await b.sync()
    b.use()
    assert len(b.store.events(p, r)) == 4 and b.store.turns(p, r) == []
    a.use()
    await a.s.set_traces(True)
    await a.sync()
    assert b"the long talk" in r0.files()[f"{d}/events.jsonl"] and f"{d}/turns/001.json" in r0.files()
    await b.sync()                                          # b did not ask for conversations, but steps that are there are complete
    b.use()
    assert b.store.events(p, r)[1]["text"] == "MODEL the long talk" and b.store.turns(p, r) == []
    assert (await b.sync())["up"] == 0
    await b.s.set_traces(True)
    await b.sync()
    b.use()
    assert b.store.turns(p, r)[0]["sent"] == "the long talk"
    # switched off again: what is there stays, nothing new goes out, and nothing is deleted anywhere
    a.use()
    await a.s.set_traces(False)
    assert (await a.sync())["up"] == 0 and f"{d}/turns/001.json" in r0.files() and b"the long talk" in r0.files()[f"{d}/events.jsonl"]
    a.store.add_event(p, r, "action", {"n": 1, "action": "print-files.export", "message": "done", "files": []})
    await a.sync()
    text = r0.files()[f"{d}/events.jsonl"]
    assert b"the long talk" in text and b"print-files.export" in text
    a.use()
    a.store.delete_project(p)
    await a.sync()
    assert not any(f.startswith(f"projects/{p}/") for f in r0.files())
    await b.sync()
    assert b.trash() == [("project", "Arm")]


# ---------------------------------------------------------------- trouble with the connection
async def wait_for(f, seconds=5.0):
    end = time.time() + seconds
    while not f():
        assert time.time() < end, "waited too long"
        await asyncio.sleep(0.01)


async def test_offline_then_again_later(gh, new, monkeypatch):
    import autorobot.sync as s
    monkeypatch.setattr(s, "BACKOFF", (0.1, 0.15, 0.2))
    a = new()
    p = a.project()
    gh.down = True
    a.use()
    st = await a.s.now()
    assert "cannot be reached" in st["problem"] and st["next_try"] > time.time() - 1 and st["busy"] is False
    await wait_for(lambda: a.s._fails >= 3)
    gh.down = False
    await wait_for(lambda: a.s.state()["last"])
    st = a.s.state()
    assert st["problem"] == "" and st["next_try"] is None and f"projects/{p}/project.yaml" in gh.repos[REPO].files() and a.s._fails == 0


async def test_connection_breaks_in_the_middle(gh, new):
    a, b = new(), new()
    p = a.project()
    a.run(p)
    await a.sync()
    rb = b.project("From b")
    for path in ("/git/commits$", "/git/trees$", "/git/refs/"):
        gh.answers.append(("POST" if "refs" not in path else "PATCH", path, 502, {}, {}))
        b.use()
        assert (await b.s.now())["problem"]
        assert b.store.project(p)                           # what has arrived stays
    await b.sync()
    await a.sync()
    a.use()
    assert a.store.project(rb) and len(gh.repos[REPO].history()) == 3


async def test_another_computer_uploads_at_the_same_moment(gh, new):
    a, b = new(), new()
    p = a.project()
    a.run(p)
    await a.sync()
    await b.sync()
    r = b.run(p, "from b")
    calls = []

    def faster(repo):
        calls.append(1)
        repo.commit({"printers/c.yaml": f"title: Printer {len(calls)}\n".encode()}, message="from c")
        if len(calls) < 3:
            gh.before_move = faster
    gh.before_move = faster
    await b.sync()
    h = [c["message"] for c in gh.repos[REPO].history()]
    assert len(calls) == 3 and h[1:4] == ["from c"] * 3 and h[0].startswith("AutoRobot")
    b.use()
    assert f"projects/{p}/runs/{r}/run.yaml" in gh.repos[REPO].files() and (b.home / "printers" / "c.yaml").read_text(encoding="utf-8") == "title: Printer 3\n"


async def test_rate_limit_waits_until_the_reset(gh, new):
    a = new(when="auto")
    a.project()
    gh.remaining, gh.reset = 2, time.time() + 1800
    a.use()
    st = await a.s.now()
    assert "limits the number" in st["problem"] and abs(st["next_try"] - gh.reset) < 2
    n = len(gh.log)
    a.s.later()                                             # a run that ends now does not ask GitHub earlier
    assert a.s._timer.when() - asyncio.get_running_loop().time() > 1700 and len(gh.log) == n
    gh.remaining = None
    gh.answers.append(("GET", "/repos/", 429, {"message": "You have exceeded a secondary rate limit"}, {"retry-after": "120"}))
    st = await a.s.now()
    assert 100 < st["next_try"] - time.time() < 121


@pytest.mark.parametrize("case,text,again", [("token", "Sign in again", False), ("read", "may only read", False), ("gone", "was not found", False), ("forbidden", "Contents: Read and write", False), ("server", "has a problem", True)])
async def test_clear_sentences_for_errors(gh, new, case, text, again):
    a = new()
    a.project()
    r = gh.repos[REPO]
    if case == "token":
        gh.users.clear()
    if case == "read":
        r.write, r.read = set(), {TOKEN}
    if case == "gone":
        del gh.repos[REPO]
    if case == "forbidden":
        gh.answers.append(("PUT", "/contents/", 403, {"message": "Resource not accessible by personal access token"}, {}))
    if case == "server":
        gh.answers += [("GET", "/repos/", 503, {}, {})] * 3
    a.use()
    st = await a.s.now()
    assert text in st["problem"] and bool(st["next_try"]) == again and st["tr"]["problem"] and TOKEN not in json.dumps(st)


async def test_a_short_server_error_is_not_even_noticed(gh, new):
    a = new()
    a.project()
    gh.answers.append(("GET", "/repos/", 502, {}, {}))
    await a.sync()


async def test_very_long_lists_and_one_big_download(gh, new, monkeypatch):
    monkeypatch.setattr(engine, "TREE_FILES", 10)
    a = new()
    p = a.project()
    for i in range(5):
        a.run(p, str(i))
    for i in range(12):
        a.entry(f"my/pin{i}")
    await a.sync()
    assert len(gh.repos[REPO].history()) == 2                   # several requests, one commit
    gh.truncate = 7
    monkeypatch.setattr(engine, "ARCHIVE", 20)
    b = new()
    n = gh.count("GET", "/git/blobs/")
    await b.sync()
    b.use()
    assert len(b.store.runs(p)) == 5 and "my/pin11" in reload_library()
    assert gh.count("GET", "/archive/") == 1 and gh.count("GET", "/git/blobs/") - n <= 1        # only the marker
    assert not (b.home / "cache" / "sync" / "archive.zip").exists()


async def test_renamed_repository(gh, new):
    a = new()
    a.project()
    await a.sync()
    r = gh.repos.pop(REPO)
    r.name = "me/new-name"
    gh.repos["me/new-name"] = r
    gh.answers.append(("GET", "/repos/me/robots$", 200, gh.about(r, TOKEN), {}))
    last = await a.sync()
    assert a.settings.get("github/repo") == "me/new-name" and last["up"] == 0


# ---------------------------------------------------------------- signing in and choosing
async def test_token_repos_choose_logout(gh, new):
    a = new(token=None, repo="")
    gh.add("me/public", TOKEN, private=False)
    gh.add("you/private", None)
    gh.repos["you/private"].read.add(TOKEN)
    st = a.s.state()
    assert (st["signed_in"], st["login"], st["repo"], st["client_id"], st["when"], st["traces"], st["conflicts"], st["code"], st["last"], st["problem"]) == (False, "", "", False, "manual", False, [], None, None, "")
    for bad in ("", "has space 1234567", "short"):
        with pytest.raises(ValueError, match="does not look like"):
            await a.s.token(bad)
    with pytest.raises(ValueError, match="classic"):
        await a.s.token("ghp_abcdefghijklmnopqrstuvwxyz0123456789")  # scan: fake
    with pytest.raises(ValueError, match="does not accept"):
        await a.s.token("github_pat_wrong")
    with pytest.raises(ValueError, match="Sign in"):
        await a.s.repos()
    assert a.vault.get("github/token") is None
    st = await a.s.token(f"  {TOKEN}\n")
    assert st["signed_in"] and st["login"] == "me" and a.vault.get("github/token") == TOKEN
    assert await a.s.repos() == [{"full_name": REPO, "private": True, "writable": True}, {"full_name": "me/public", "private": False, "writable": True}, {"full_name": "you/private", "private": True, "writable": False}]
    for repo, text in (("me/public", "not private"), ("you/private", "may only read"), ("me/none", "was not found"), ("../x", "name/repository"), ("me", "name/repository")):
        with pytest.raises(ValueError, match=text):
            await a.s.choose(repo)
    assert a.settings.get("github/repo") == ""
    assert "Choose a repository" in (await a.s.now())["problem"]
    st = await a.s.choose(f"https://github.com/{REPO}.git")
    assert st["repo"] == REPO and st["private"] is True
    a.project()
    await a.sync()
    assert all(TOKEN not in f.read_text(encoding="utf-8", errors="ignore") for f in a.home.rglob("*") if f.is_file())
    a.use()
    st = await a.s.logout()
    assert not st["signed_in"] and st["login"] == "" and a.vault.get("github/token") is None
    assert "Sign in" in (await a.s.now())["problem"]


async def test_sign_in_with_a_code(gh, new):
    a = new(token=None, repo="")
    with pytest.raises(ValueError, match="not set up"):
        await a.s.login()
    a.settings.set("github/client_id", "Iv23test")
    gh.users["ghu_abc1234567"] = "me"
    gh.device = [{"error": "authorization_pending"}, {"error": "authorization_pending"}, {"access_token": "ghu_abc1234567", "refresh_token": "ghr_1", "expires_in": 28800}]
    st = await a.s.login()
    assert st["code"]["user_code"] == "WDJB-MJHT" and st["code"]["verification_uri"].endswith("/login/device") and st["code"]["expires"] > time.time() and not st["signed_in"]
    await wait_for(lambda: a.s.state()["signed_in"] and a.s.code is None)
    assert a.s.state()["login"] == "me" and a.events[-1][1]["signed_in"] and a.vault.get("github/refresh") == "ghr_1"
    # 8 hours later GitHub wants a new token
    gh.repos[REPO].write.add("ghu_new1234567")
    a.settings.set("github/repo", REPO)
    a.project()
    del gh.users["ghu_abc1234567"]
    gh.users["ghu_new1234567"] = "me"
    gh.refreshes["ghr_1"] = {"access_token": "ghu_new1234567", "refresh_token": "ghr_2"}
    await a.sync()
    assert a.vault.get("github/token") == "ghu_new1234567" and a.vault.get("github/refresh") == "ghr_2"
    # the refresh token is not valid any more
    gh.users.clear()
    a.use()
    assert "Sign in again" in (await a.s.now())["problem"]


@pytest.mark.parametrize("error,text", [("access_denied", "canceled"), ("expired_token", "expired"), ("something_new", "something_new")])
async def test_sign_in_that_fails(gh, new, error, text):
    a = new(token=None, repo="")
    a.settings.set("github/client_id", "Iv23test")
    gh.device = [{"error": error}]
    await a.s.login()
    await wait_for(lambda: a.s.state()["problem"])
    st = a.s.state()
    assert text in st["problem"] and st["code"] is None and not st["signed_in"]


# ---------------------------------------------------------------- when it runs
async def test_later_waits_and_runs_once(gh, new, monkeypatch):
    import autorobot.sync as s
    monkeypatch.setattr(s, "WAIT", 0.05)
    a = new(when="auto")
    a.project()
    for _ in range(5):
        a.s.later()
    await wait_for(lambda: a.s.state()["last"])
    assert gh.count("PUT", "/contents/") == 1 and len(gh.repos[REPO].history()) == 2
    await a.s.set_when("manual")
    n = len(gh.log)
    a.s.later()
    await asyncio.sleep(0.12)
    assert len(gh.log) == n and a.settings.get("github/when") == "manual"
    with pytest.raises(ValueError):
        await a.s.set_when("sometimes")
    await a.s.set_when("auto")
    await wait_for(lambda: len(gh.log) > n)
    await a.s.close()
    n = len(gh.log)
    a.s.later()
    await asyncio.sleep(0.12)
    assert len(gh.log) == n


async def test_two_clicks_do_not_run_at_the_same_time(gh, new):
    a = new()
    a.project()
    a.use()
    await asyncio.gather(a.s.now(), a.s.now(), a.s.now())
    assert not a.s.problem and len(gh.repos[REPO].history()) == 2


async def test_restore_and_sync_do_not_overlap(new, tmp_path):
    a = new()
    a.project()
    a.use()
    backup.make(tmp_path / "x.zip")
    assert backup.WORKSPACE.acquire(blocking=False)
    try:
        st = await a.s.now()
        assert "being restored" in st["problem"] and st["next_try"]
        with pytest.raises(ValueError, match="sync is running"):
            backup.restore(tmp_path / "x.zip")
    finally:
        backup.WORKSPACE.release()


async def test_file_that_changes_during_the_sync_is_not_overwritten(gh, new):
    a, b = new(), new()
    a.entry(d=3)
    await a.sync()
    await b.sync()
    a.entry(d=4)
    await a.sync()

    def edit(method, path):
        if "/git/blobs/" in path:
            b.entry(d=77)
    gh.on_request = edit
    await b.sync()
    gh.on_request = None
    assert b"d: 77" in (b.home / "library" / "standard" / "my__pin.yaml").read_bytes()
    await b.sync()
    assert len(b.s.state()["conflicts"]) == 1


# ---------------------------------------------------------------- the whole app
async def test_a_real_run_on_two_computers_through_the_server(gh, tmp_path, monkeypatch):
    """With the real Manager and the commands of the interface. The second computer can build and check what it got."""
    from autorobot.core.manager import Manager
    from autorobot.server import Server
    monkeypatch.setattr(vault, "_vault", None)              # both computers are in one process and share the vault
    srvs = []

    async def computer(name):
        home = tmp_path / name
        home.mkdir()
        monkeypatch.setenv("AUTOROBOT_HOME", str(home))
        reload_library()
        s = Server(Manager(Settings()), "t")
        s.parts["sync"] = Sync(s.m, api=gh.url, web=gh.url)
        srvs.append(s)
        assert json.dumps(await s.cmd_sync_state())
        await s.cmd_sync_when("manual")
        await s.cmd_sync_token(TOKEN)
        assert (await s.cmd_sync_choose((await s.cmd_sync_repos())[0]["full_name"]))["private"]
        return s
    try:
        a = await computer("a")
        p = (await a.cmd_project_example("swing-link", model="scripted"))["id"]
        r = (await a.cmd_run_start(p))["id"]
        assert (await a.m.wait(p, r))["status"] == "passed"
        st = await a.cmd_sync_now()
        assert st["problem"] == "" and st["last"]["skipped"] == [] and json.dumps(st)
        b = await computer("b")
        st = await b.cmd_sync_now()
        assert st["problem"] == "" and st["last"]["modules"] == []
        d = await b.cmd_project_get(p)
        assert d["runs"][0]["status"] == "passed" and len(d["versions"]) > 1 and d["versions"][-1]["status"] == "pass" and all(s["status"] != "off" for s in d["versions"][-1]["funnel"][:5])
        n = d["versions"][-1]["n"]
        assert not (await b.cmd_version_get(p, r, n))["rebuilt"]
        await b.cmd_version_rebuild(p, r, n)
        v = await b.cmd_version_get(p, r, n)
        assert v["rebuilt"] and v["servos"] and v["making"]
        again = await b.m.check(p, v["design"], "Again", {"run": r, "n": n}, wait=True)
        assert again["status"] == "pass" and (await b.cmd_sync_now())["last"]["up"] == 4
        rows = await b.cmd_storage_state()
        assert rows["trash"] == [] and await b.cmd_storage_clean() >= 0
        assert (await b.cmd_storage_backup(True))["name"].endswith(".zip")
        await b.cmd_project_delete(p)
        t, = (await b.cmd_storage_state())["trash"]
        await b.cmd_storage_untrash(t["id"])
        assert (await b.cmd_project_get(p))["versions"][-1]["n"] == again["n"]
    finally:
        for s in srvs:
            await s.m.shutdown()
            await s.sync.close()


def _content(c) -> dict:
    """Everything that should be the same on all computers."""
    c.use()
    out = {"settings.yaml": rules.settings_out(c.settings.own)}
    for top in rules.TOP:
        for f, rel in backup.walk(c.home / top):
            kind = rules.how(rel)
            if kind:
                out[rel] = "" if top == "deleted" else rules.cut_events(f.read_bytes()) if kind == "events" else rules.parse(rel, f.read_bytes()) if kind == "fields" else f.read_bytes()
    return out


@pytest.mark.parametrize("seed", range(int(os.environ.get("AUTOROBOT_TEST_SEEDS", 3))))
async def test_random_work_on_three_computers(gh, new, seed):
    """In the end all have the same, and no run is lost that nobody deleted. AUTOROBOT_TEST_SEEDS=200 tries more histories."""
    rnd, pcs, made, deleted = random.Random(seed), [new(), new(), new()], set(), set()
    for step in range(60):
        c = rnd.choice(pcs).use()
        ps = [p["id"] for p in c.store.projects()]
        p = rnd.choice(ps) if ps else None
        runs = [r["id"] for r in c.store.runs(p)] if p else []
        do = rnd.choice(["project", "run", "run", "edit", "report", "entry", "entry", "module", "setting", "delete run", "delete project", "delete entry", "delete module", "trash", "sync", "sync", "sync", "sync", "resolve", "break", "race"])
        if do == "project" and len(ps) < 4:
            c.project(rnd.choice(["Arm", "Leg", "Hand"]))
        elif do == "run" and p:
            made.add(c.run(p, str(step)))
        elif do == "edit" and p:
            c.store.update_project(p, **{rnd.choice(["title", "notes", "model"]): f"x{step}"})
        elif do == "report" and runs:
            v = c.store.versions(p)[0]
            c.store.save_reports(p, v["run"], v["n"], [*c.store.reports(p, v["run"], v["n"]), {"check": f"x{step}", "status": "pass"}])
            c.store.add_event(p, v["run"], "action", {"n": v["n"], "action": f"x{step}", "message": "m"})
        elif do == "entry":
            c.entry(f"my/e{rnd.randrange(3)}", d=step)
        elif do == "module":
            c.module(f"mod{rnd.randrange(2)}", str(step))
        elif do == "setting":
            c.settings.set(*rnd.choice([("theme", f"t{step}"), ("language", f"l{step}"), ("limits/turns", step), ("limits/versions", step), ("theme", None)]))
        elif do == "delete run" and runs:
            deleted.add(runs[0])
            c.store.delete_run(p, runs[0])
        elif do == "delete project" and p and step % 2:
            deleted |= set(runs)
            c.store.delete_project(p)
        elif do == "delete entry" and (files := sorted((c.home / "library").rglob("*.yaml"))):
            backup.discard(rnd.choice(files).relative_to(c.home).as_posix())
        elif do == "delete module" and (c.home / "modules" / "mod0").exists():
            c.modules.scan()
            c.modules.restore("mod0")
        elif do == "trash" and (rows := backup.trash_list()):
            try:
                backup.trash_restore(rnd.choice(rows)["id"])
            except ValueError:                              # its place is taken, or its project is gone
                pass
        elif do == "sync":
            await c.sync()
        elif do == "resolve":
            for x in c.s.state()["conflicts"][:1]:
                await c.s.resolve(x["id"], rnd.choice(["mine", "theirs", "both"]))
        elif do == "break":
            gh.answers.append((*rnd.choice([("POST", "/git/trees$"), ("POST", "/git/commits$"), ("PATCH", "/git/refs/"), ("GET", "/git/blobs/")]), 400, {}, {}))
            await c.s.now()
            gh.answers.clear()
        elif do == "race":
            gh.before_move = lambda repo: repo.commit({"projects/race/project.yaml": f"title: Race {step}\ncreated: 5\n".encode()})  # noqa: B023
            await c.sync()
            gh.before_move = None
    for _ in range(8):
        for c in pcs:
            c.use()
            for x in c.s.state()["conflicts"]:
                await c.s.resolve(x["id"], "mine")
            assert (await c.sync())["skipped"] == []
    assert [(await c.sync())["up"] for c in pcs] == [0, 0, 0]
    first = _content(pcs[0])
    assert all(_content(c) == first for c in pcs[1:])
    assert made - deleted <= {r["id"] for p in pcs[0].use().store.projects() for r in pcs[0].store.runs(p["id"])}
