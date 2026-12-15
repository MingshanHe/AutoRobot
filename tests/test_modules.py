"""Harness modules: loading, switching, editing copies, templates, installing, freezing for a run, and what the model sees."""
import io
import json
import shutil
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml
from conftest import ROOT, rules, sample

from autorobot import printers, sdk
from autorobot.core.compose import compose
from autorobot.core.modules import FACTORY, Frozen, ModuleError, Modules, load, read_manifest, short_error, trash, verify
from autorobot.core.templates import TEMPLATES
from autorobot.paths import MODULES_DIR
from autorobot.settings import Settings

LIMITS = {"usd_per_run": 3, "versions": 12, "turns": 100, "minutes": 45, "output_tokens": 200_000}


@pytest.fixture
def mods(sandbox):
    return Modules(Settings())


def write(folder: Path, files: dict[str, str]) -> Path:
    for n, t in files.items():
        (folder / n).parent.mkdir(parents=True, exist_ok=True)
        (folder / n).write_text(t, encoding="utf-8")
    return folder


def spec(id, place="loop", **more):
    return yaml.safe_dump({"id": id, "version": "1.0.0", "api": 1, "place": place, "title": id.title(), **more})


# ---------------------------------------------------------------- the built-in modules
def test_every_builtin_module_loads_and_describes_itself(mods):
    assert mods.problems == []
    d = mods.describe()
    json.dumps(d, default=str)
    assert {m["id"] for m in d["modules"]} == {p.name for p in MODULES_DIR.iterdir() if p.is_dir()}
    for m in d["modules"]:
        assert m["title"] and m["summary"], m["id"]
        if m["status"] == "active":
            assert m["why"] == "", (m["id"], m["why"])
            if m["place"] in ("design", "checks", "loop"):
                assert any(m["offers"].values()), m["id"]
    assert all(m["status"] == "active" for m in d["modules"])
    assert [p["id"] for p in d["places"]] == ["design", "context", "loop", "checks", "after"]
    by_place = {}
    for m in d["modules"]:
        by_place.setdefault(m["place"], []).append(m["id"])
    assert list(d["modules"][0].keys())[:2] == ["id", "place"] and by_place["design"][0] == "parametric", "modules are ordered by place, then by order"


def test_the_standard_setup_is_ready_to_run(mods):
    on, idle = mods.active()
    assert idle == {} and "fusion" not in on and "ask-each-version" not in on, "these two are off unless the user asks"
    assert {"parametric", "until-passes", "simulation", "print-files"} <= set(on)
    assert mods.warnings() == {}
    assert Frozen(mods.freeze()).tools().keys() >= {"put_part", "set_params", "library_search", "plan_motion"}


def test_each_module_offers_what_its_manifest_promises(mods):
    sim = mods.all["simulation"].loaded()
    assert {c.stage for c in sim.checks} == {"sim"}
    assert {h.event for h in mods.all["until-passes"].loaded().hooks} == {"after_version", "before_turn", "after_turn"}
    assert [a.id for a in mods.all["print-files"].loaded().actions] == ["export", "record"]
    assert mods.all["fusion"].loaded().actions[0].exclusive == "Fusion"


def test_loading_the_same_content_twice_gives_the_same_objects(mods):
    a, b = load(mods.all["structure"].path)[1], load(mods.all["structure"].path)[1]
    assert a is b


# ---------------------------------------------------------------- switching
def test_switch_off_and_on_is_saved_in_the_setup(mods, sandbox):
    mods.switch(None, "simulation", False)
    assert not mods.is_on("simulation") and "simulation" not in mods.active()[0]
    assert yaml.safe_load((sandbox / "settings.yaml").read_text(encoding="utf-8"))["setups"]["Standard"]["on"] == {"simulation": False}
    assert Modules(Settings()).is_on("simulation") is False, "a new start sees the same choice"
    mods.switch(None, "simulation", True)
    assert mods.is_on("simulation")
    mods.get("fusion").manifest.status = "planned"          # no built-in module is only planned any more
    with pytest.raises(ModuleError, match="planned"):
        mods.switch(None, "fusion", True)
    with pytest.raises(ModuleError, match="There is no module nope"):
        mods.switch(None, "nope", True)


def test_needs_and_provides_cascade(mods):
    """Switching off the design format takes every module down that needs it, and says why."""
    mods.switch(None, "parametric", False)
    on, idle = mods.active()
    assert "parametric" not in on and "structure" not in on and "library-catalog" not in on and "print-rules" not in on
    assert "Needs design-format" in idle["library-catalog"] and "assembly-geometry" in idle["structure"] + idle["assembly"]
    d = mods.describe()
    row = next(m for m in d["modules"] if m["id"] == "assembly")
    assert row["on"] and not row["active"] and "Needs" in row["why"], "it is switched on, but idle"
    assert set(d["warnings"]) >= {"design", "checks"}


def test_a_chain_of_needs_goes_down_together(mods):
    """simulation provides `simulation`; a module that needs it follows it down."""
    write(mods.user_dir / "wants-sim", {"module.yaml": spec("wants-sim", "after", needs=["simulation"]), "x.py": ""})
    mods.scan()
    mods.switch(None, "wants-sim", True)
    assert "wants-sim" in mods.active()[0]
    mods.switch(None, "simulation", False)
    assert "wants-sim" not in mods.active()[0] and "simulation" in mods.active()[1]["wants-sim"]


def test_empty_places_are_warned_about(mods):
    for i in ("until-passes", "cost-limit", "pause-and-retry"):
        mods.switch(None, i, False)
    assert mods.warnings() == {"loop": "Runs one turn, then stops."}
    for i in ("structure", "assembly", "printability", "simulation"):
        mods.switch(None, i, False)
    assert set(mods.warnings()) == {"loop", "checks"}
    assert [p["empty"] for p in mods.describe()["places"]][0] == sdk.PLACES["design"][1]


def test_settings_are_cleaned_and_kept_per_setup(mods):
    mods.set_value(None, "simulation", "tracking_limit_deg", "4.5")
    assert mods.values("simulation")["tracking_limit_deg"] == 4.5 and mods.values("simulation")["peak_torque_ratio"] == 0.5
    for args, why in ((("simulation", "tracking_limit_deg", "wide"), "must be a number"), (("simulation", "nope", 1), "has no setting"), (("your-notes", "text", 5), None)):
        if why:
            with pytest.raises(ModuleError, match=why):
                mods.set_value(None, *args)
    mods.set_value(None, "your-notes", "text", 5)
    assert mods.values("your-notes")["text"] == "5"
    mods.copy_setup("Standard", "Mine")
    mods.set_value("Mine", "simulation", "tracking_limit_deg", 1)
    assert mods.values("simulation", "Mine")["tracking_limit_deg"] == 1 and mods.values("simulation")["tracking_limit_deg"] == 4.5


def test_setups_factory_copy_reset(mods):
    assert mods.setups()[:2] == list(FACTORY)
    quick = mods.active("Quick draft")[0]
    assert "simulation" not in quick and "printability" not in quick and "structure" in quick
    assert mods.values("cost-limit", "Quick draft")["usd_per_run"] == 1.0
    for bad in ("", "a/b", "x" * 41, "Standard"):
        with pytest.raises(ModuleError):
            mods.copy_setup("Standard", bad)
    mods.copy_setup("Quick draft", "Mine")
    mods.settings.set("setup", "Mine")
    assert "Mine" in mods.setups() and not mods.is_on("simulation")
    mods.reset_setup("Mine")
    assert "Mine" not in mods.setups() and mods.settings.get("setup") == "Standard"
    mods.switch("Quick draft", "simulation", True)
    assert mods.describe()["changed"] == ["Quick draft"]
    mods.reset_setup("Quick draft")
    assert not mods.is_on("simulation", "Quick draft")
    with pytest.raises(ModuleError, match="There is no setup nope"):
        mods.setup("nope")


# ---------------------------------------------------------------- editing a copy
LOOP = (MODULES_DIR / "until-passes" / "loop.py").read_text(encoding="utf-8")


def test_a_syntax_error_is_reported_with_file_and_line_and_changes_nothing(mods):
    r = mods.save("until-passes", {"loop.py": LOOP + "\ndef broken(:\n"})
    assert not r["ok"] and r["step"] == "syntax" and r["file"] == "loop.py" and r["line"] > 5 and "loop.py, line" in r["error"]
    assert not mods.all["until-passes"].mine and not (mods.user_dir / "until-passes").exists()


def test_a_failing_own_test_stops_the_save(mods):
    r = mods.save("until-passes", {"test_mine.py": "def test_x():\n    assert 1 == 2\n"})
    assert not r["ok"] and r["step"] == "tests" and ("test_mine.py" in r["error"] or "assertion" in r["error"])
    assert [t["ok"] for t in r["tests"]] == [False]
    assert not (mods.user_dir / "until-passes").exists()


def test_a_module_that_does_not_load_or_changes_its_id_is_refused(mods):
    r = mods.save("until-passes", {"loop.py": "raise RuntimeError('no')\n"})
    assert not r["ok"] and r["step"] == "load" and "no" in r["error"]
    r = mods.save("until-passes", {"module.yaml": (MODULES_DIR / "until-passes" / "module.yaml").read_text(encoding="utf-8").replace("id: until-passes", "id: other-one")})
    assert not r["ok"] and r["step"] == "manifest" and "Keep the id until-passes" in r["error"]
    for name in ("../evil.py", "a b.py", "x.exe", "/abs.py", ".hidden.py"):
        with pytest.raises(ModuleError, match="not a file name"):
            mods.save("until-passes", {name: ""})


def test_a_good_edit_makes_a_copy_that_wins_and_can_be_diffed_and_restored(mods, sandbox):
    new = LOOP.replace('"All checks passed"', '"Everything passed"')
    r = mods.save("until-passes", {"loop.py": new, "test_mine.py": "from autorobot.sdk.testing import loop\n\n\ndef test_stop():\n    d = loop('after_version', passed=True)\n    assert d.kind == 'stop' and d.text == 'Everything passed'\n"})
    assert r["ok"] and [t["name"] for t in r["tests"]] == ["test_stop"], r
    m = mods.all["until-passes"]
    assert m.mine and m.origin == MODULES_DIR / "until-passes" and m.path == sandbox / "modules" / "until-passes"
    diff = mods.diff("until-passes")
    assert "-    return stop(\"All checks passed\"" not in diff and '-        return stop("All checks passed", "passed")' in diff and '+        return stop("Everything passed", "passed")' in diff
    assert "yours/test_mine.py" in diff and mods.diff("structure") == ""
    assert mods.describe()["modules"][[x["id"] for x in mods.describe()["modules"]].index("until-passes")]["edited"] is True
    assert mods.is_on("until-passes"), "an edited copy of a built-in module keeps the built-in switch"
    names = [f["name"] for f in mods.files("until-passes")]
    assert names[:1] == ["module.yaml"] and names[-1] == "test_mine.py"
    mods.restore("until-passes")
    assert not mods.all["until-passes"].mine and (sandbox / "trash").glob("*until-passes*") and mods.diff("until-passes") == ""


def test_changed_checks_change_the_checks_digest(mods):
    a = mods.checks_digest()
    assert mods.checks_digest() == a, "stable"
    mods.set_value(None, "simulation", "tracking_limit_deg", 9)
    b = mods.checks_digest()
    assert b != a, "a setting of a check"
    mods.set_value(None, "your-notes", "text", "hello")
    assert mods.checks_digest() == b, "a context module is not a check"
    mods.switch(None, "printability", False)
    assert mods.checks_digest() != b, "fewer checks"
    c = mods.checks_digest()
    src = (MODULES_DIR / "structure" / "checks.py").read_text(encoding="utf-8")
    assert mods.save("structure", {"checks.py": src + "\n# a comment\n"})["ok"]
    assert mods.checks_digest() != c, "code of a check"
    d = mods.checks_digest()
    mods.switch(None, "until-passes", False)
    assert mods.checks_digest() == d, "a loop module does not change how designs are judged"
    assert mods.checks_digest("Quick draft") != d


# ---------------------------------------------------------------- templates
def test_every_template_makes_a_module_that_passes_its_own_tests_and_can_be_switched_on(mods):
    ids = {t: mods.create(t, f"My {t}") for t in TEMPLATES}
    assert set(TEMPLATES) == {"check", "tool", "context", "loop", "action", "panel"} and ids["check"] == "my-check"
    with ThreadPoolExecutor(6) as ex:
        results = dict(zip(ids, ex.map(lambda t: verify(mods.all[ids[t]].path, ids[t]), ids)))
    for t, r in results.items():
        assert r["ok"], (t, r["error"])
        assert t in ("context", "panel") or r["tests"], t
    for t, i in ids.items():
        m = mods.all[i]
        assert m.mine and m.origin is None and not mods.is_on(i), "a module of your own starts switched off"
        mods.switch(None, i, True)
        assert i in mods.active()[0], (i, mods.active()[1])
        assert m.manifest.title == f"My {t}" and not m.error
    row = {m["id"]: m for m in mods.describe()["modules"]}
    assert row["my-check"]["offers"]["checks"] == [{"id": "my_check", "title": "My check", "stage": "print"}] and row["my-tool"]["offers"]["tools"] == ["my_tool"]
    assert row["my-loop"]["offers"]["hooks"] == ["after_version"] and row["my-action"]["offers"]["actions"] == ["My action"]


def test_a_template_check_judges_a_design(mods):
    mods.create("check", "Weight")
    from autorobot.sdk import testing
    from autorobot.core.modtest import main
    testing.current = load(mods.all["weight"].path)
    s = testing.sample("swing-link")
    assert s.check("weight", max_grams=1000).status == "pass" and s.check("weight", max_grams=1).status == "fail"
    with pytest.raises(AssertionError, match="no setting nope"):
        s.check("weight", nope=1)
    with pytest.raises(AssertionError, match="no check called missing"):
        s.check("missing")


def test_create_checks_the_name(mods):
    assert mods.create("loop", "Ask Me! Please", "") == "ask-me-please"
    for args, why in ((("nope", "x"), "There is no template"), (("loop", "x"), "at least two"), (("loop", "Ask me please"), "already a module"), (("tool", "Parametric"), "already a module")):
        with pytest.raises(ModuleError, match=why):
            mods.create(*args)
    assert mods.create("tool", 'Say "hi"') == "say-hi"
    assert yaml.safe_load((mods.user_dir / "say-hi" / "module.yaml").read_text(encoding="utf-8"))["title"] == "Say 'hi'", "quotes in a title cannot break the manifest"


def test_the_prompt_of_a_context_module_gets_its_settings(mods):
    mods.create("context", "House style")
    mods.switch(None, "house-style", True)
    mods.set_value(None, "house-style", "style", "square corners")
    rows = mods.freeze()
    texts = {p["module"]: p["text"] for p in Frozen(rows).prompts()}
    assert "square corners" in texts["house-style"] and "{settings." not in texts["house-style"]


# ---------------------------------------------------------------- installing
def module_folder(tmp_path, id="from-elsewhere", **files):
    return write(tmp_path / "src" / id, {"module.yaml": spec(id), "loop.py": "from autorobot.sdk import hook\n\n\n@hook('after_turn')\ndef x(ctx):\n    return None\n", **files})


def test_install_from_a_folder_stays_off(mods, tmp_path):
    src = module_folder(tmp_path)
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "x.pyc").write_bytes(b"x")
    i = mods.install(str(src))
    m = mods.all[i]
    assert m.mine and m.manifest.source == "folder" and not mods.is_on(i) and not (m.path / "__pycache__").exists()
    for bad, why in ((str(tmp_path / "nothing"), "is not a folder"), (str(src), "already a module")):
        with pytest.raises(ModuleError, match=why):
            mods.install(bad)
    old = write(tmp_path / "old", {"module.yaml": spec("old-api", api=7), "a.py": ""})
    with pytest.raises(ModuleError, match="interface version 7"):
        mods.install(str(old))
    with pytest.raises(ModuleError, match="has no module.yaml"):
        mods.install(str(tmp_path))


def fake_zip(entries: dict[str, str], root="repo-main") -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in entries.items():
            z.writestr(f"{root}/{n}" if root else n, t)
    return b.getvalue()


def test_install_from_a_github_address_with_a_fake_download(mods):
    seen = []
    z = fake_zip({"README.md": "x", "mods/cool/module.yaml": spec("cool"), "mods/cool/loop.py": "", "mods/other/module.yaml": spec("other")})
    i = mods.install("https://github.com/someone/repo/tree/main/mods/cool", fetch=lambda url: (seen.append(url), z)[1])
    assert i == "cool" and seen == ["https://codeload.github.com/someone/repo/zip/main"]
    assert mods.all["cool"].manifest.source == "https://github.com/someone/repo/tree/main/mods/cool" and not (mods.user_dir / "other").exists()
    j = mods.install("https://github.com/someone/repo.git", fetch=lambda url: fake_zip({"module.yaml": spec("whole"), "x.py": ""}))
    assert j == "whole"
    for url, why in (("https://github.com/someone", "Give an address like"), ("https://example.com/a/b", "Give an address like")):
        with pytest.raises(ModuleError, match=why):
            mods.install(url, fetch=lambda u: b"")
    with pytest.raises(ModuleError, match="no such folder"):
        mods.install("https://github.com/someone/repo/tree/main/missing", fetch=lambda u: z)


@pytest.mark.parametrize("evil", ["mods/cool/../../../evil.py", "mods/cool/a/../../../../evil.py", "mods/cool//evil.py", "mods/cool/C:/evil.py"])
def test_install_refuses_file_names_that_leave_the_folder(mods, sandbox, evil):
    z = fake_zip({"mods/cool/module.yaml": spec("cool"), evil: "import os"})
    with pytest.raises(ModuleError, match="leaves its folder"):
        mods.install("https://github.com/someone/repo/tree/main/mods/cool", fetch=lambda u: z)
    assert not (mods.user_dir / "cool").exists() and not list(sandbox.rglob("evil.py")) and not Path("C:/evil.py").exists()


def test_install_stops_at_50_megabytes(sandbox):
    from autorobot.core import modules
    big = io.BytesIO()
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("r/module.yaml", "x" * 51_000_000)
    with pytest.raises(ModuleError, match="larger than 50 MB"):
        modules._unzip(big.getvalue(), sandbox / "w", "")


# ---------------------------------------------------------------- trouble
def test_a_broken_module_is_reported_and_the_app_goes_on(mods):
    write(mods.user_dir / "crashes", {"module.yaml": spec("crashes"), "loop.py": "import nothing_here_exists\n"})
    write(mods.user_dir / "mismatch", {"module.yaml": spec("something-else")})
    write(mods.user_dir / "future", {"module.yaml": spec("future", api=9)})
    write(mods.user_dir / "no-yaml", {"x.py": ""})
    write(mods.user_dir / "bad-yaml", {"module.yaml": "id: [unclosed"})
    mods.scan()
    assert {p["id"] for p in mods.problems} == {"mismatch", "future", "no-yaml", "bad-yaml"}
    why = {p["id"]: p["error"] for p in mods.problems}
    assert "holds a module with the id something-else" in why["mismatch"] and "version 9" in why["future"] and "no module.yaml" in why["no-yaml"] and why["bad-yaml"].startswith("module.yaml:")
    mods.switch(None, "crashes", True)
    on, idle = mods.active()
    assert "crashes" not in on and "ModuleNotFoundError" in idle["crashes"] and "loop.py, line 1" in idle["crashes"]
    assert "structure" in on and "until-passes" in on
    row = next(m for m in mods.describe()["modules"] if m["id"] == "crashes")
    assert row["on"] and not row["active"] and "nothing_here_exists" in row["why"]
    assert "ModuleNotFoundError" in short_error(ModuleNotFoundError("x"))


def test_a_broken_edit_of_a_builtin_leaves_the_original_in_place(mods):
    (mods.user_dir / "structure").mkdir(parents=True)
    (mods.user_dir / "structure" / "module.yaml").write_text("id: [", encoding="utf-8")
    mods.scan()
    assert not mods.all["structure"].mine and any(p["id"] == "structure" for p in mods.problems)


def test_two_tools_with_one_name_are_refused(mods):
    tool = "from autorobot.sdk import tool\n\n\n@tool('dup', 'x')\ndef dup(ctx):\n    return 1\n"
    for i in ("dup-one", "dup-two"):
        write(mods.user_dir / i, {"module.yaml": spec(i, "design"), "tools.py": tool})
    mods.scan()
    for i in ("dup-one", "dup-two"):
        mods.switch(None, i, True)
    with pytest.raises(ModuleError, match="Two modules offer a tool called dup: dup-one and dup-two"):
        Frozen(mods.freeze(), ("design", "context", "loop")).tools()


# ---------------------------------------------------------------- freezing
def test_a_frozen_run_keeps_working_after_the_module_is_edited_or_removed(mods):
    rows = mods.freeze()
    row = next(r for r in rows if r["id"] == "until-passes")
    assert row["digest"] == mods.all["until-passes"].digest and row["edited"] is False and row["settings"] == {"reminders": 2}
    new = LOOP.replace('"All checks passed"', '"Frozen text"')
    assert mods.save("until-passes", {"loop.py": new})["ok"]
    assert mods.freeze()[[r["id"] for r in mods.freeze()].index("until-passes")]["digest"] != row["digest"]
    old = Frozen(rows, ("loop",))
    hook = next(h for h, _ in old.each("hooks") if h.event == "after_version")
    assert hook.fn(sdk.LoopContext({}, {}, {}, passed=True)).text == "All checks passed", "the run still has the code it started with"
    mods.restore("until-passes")
    shutil.rmtree(mods.user_dir, ignore_errors=True)
    assert Frozen(rows, ("loop",)).each("hooks") and old.path(row).exists()


def test_freezing_the_same_content_twice_copies_once(mods, sandbox):
    a, b = mods.freeze(), mods.freeze()
    assert a == b
    folders = list((sandbox / "snapshots" / "modules").iterdir())
    assert len(folders) == len(a) and not any("__pycache__" in str(f) for d in folders for f in d.rglob("*"))


# ---------------------------------------------------------------- what the model sees
def compose_for(mods, setup=None):
    r = rules()
    p = printers.load("bambu-x1c_0.4mm_pla")
    return compose(Frozen(mods.freeze(setup), ("design", "context", "loop")), {**sample("swing-link")["task"], "made": []}, r, LIMITS, p)


def test_the_first_message_has_the_task_and_the_system_prompt_the_rules(mods):
    c = compose_for(mods)
    assert "# Task: Swing link" in c["first"] and "You can submit 12 versions" in c["first"] and "Goals." in c["first"]
    assert "0.4" in c["system"] or "wall" in c["system"].lower()
    names = [t["name"] for t in c["tools"]]
    assert names[-2:] == ["submit_design", "ask_user"] and {"put_part", "library_search"} <= set(names) and len(names) == len(set(names))
    where = {(p["module"], p["where"]) for p in c["pieces"]}
    assert ("task-brief", "first") in where and ("print-rules", "system") in where and ("", "tools") in where
    assert all(p["text"] for p in c["pieces"])


def test_without_a_context_module_the_model_sees_only_the_users_message(mods):
    for i in ("task-brief", "print-rules", "library-catalog", "your-notes"):
        mods.switch(None, i, False)
    c = compose_for(mods)
    assert c["first"].startswith("A link on the desk") and "Goals." not in c["first"] and "Your message" in {p["title"] for p in c["pieces"]}
    assert "# What a design consists of" in c["system"], "the design format brings its own explanation"


def test_without_a_design_format_there_is_nothing_to_build_with(mods):
    mods.switch(None, "parametric", False)
    with pytest.raises(ModuleError, match="No design format"):
        compose_for(mods)


def test_a_notes_module_adds_the_users_words(mods):
    mods.set_value(None, "your-notes", "text", "I have no heat-set inserts")
    c = compose_for(mods)
    assert "I have no heat-set inserts" in (c["system"] + c["first"])
