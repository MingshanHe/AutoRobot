"""scripts/package.py and app/electron-builder.yml: what goes into an installer and where, and the notes of a release. Nothing is built here."""
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import package  # noqa: E402

read = lambda p: (ROOT / p).read_text(encoding="utf-8")  # noqa: E731


def test_the_installer_has_everything_the_core_reads():
    """Whatever the core reads next to its own package must be listed in CORE, or an installed AutoRobot would miss it."""
    asked = set()
    for f in (ROOT / "autorobot").rglob("*.py"):
        for first, more in re.findall(r'\bROOT / "([^"]+)"((?: / "[^"]+")*)', f.read_text(encoding="utf-8")):
            asked.add("/".join([first, *re.findall(r'"([^"]+)"', more)]))
    assert {"modules", "app/renderer", "NOTICE"} <= asked, "this test no longer finds the paths"
    for p in sorted(asked):
        assert any(p == c or p.startswith(f"{c}/") for c in package.CORE), f"{p} is not in CORE of scripts/package.py"
    assert all((ROOT / c).exists() for c in package.CORE)


def test_the_builder_puts_things_where_the_shell_looks():
    cfg, main = yaml.safe_load(read("app/electron-builder.yml")), read("app/main.js")
    assert {r["to"] for r in cfg["extraResources"]} == set(re.findall(r"path\.join\(RES, '(\w+)'", main)) == {"core", "python"}
    assert {r["from"] for r in cfg["extraResources"]} == {"../core", "../python"}, "scripts/package.py prepares these two folders"
    for f in ["electron-builder.yml", *cfg["files"]]:
        assert (ROOT / "app" / f).is_file() and f.split("/")[0] in package.SHELL, f
    assert f"'{cfg['appId']}'" in main, "notifications and the installer use different names"
    assert cfg["win"]["publish"] == [{"provider": "github", "owner": "MingshanHe", "repo": "AutoRobot"}] and "publish" not in cfg and cfg["mac"]["publish"] is None, "an unsigned Mac app cannot update itself"


def test_the_runtime_is_the_python_of_the_project():
    assert package.RUNTIME[0].startswith("3.12."), "the lock files are made for Python 3.12"
    assert all(re.fullmatch(r"[0-9a-f]{64}", sha) for _, sha in package.RUNTIMES.values())


def test_notes_of_one_version():
    text = "# Changelog\n\n## Not released yet\n\n- a\n\n## 1.2.0\n\n- b\n- c\n\n## 1.10.0\r\n\r\nold\r\n\n## 1.0.0\n\n"
    assert package.notes("1.2.0", text) == "- b\n- c"
    assert package.notes("1.10.0", text) == "old"
    for missing in ("1.2", "2.0.0", "1.0.0"):          # no such heading, and a heading with nothing below it
        with pytest.raises(SystemExit):
            package.notes(missing, text)
    assert package.notes(package.version()), "CHANGELOG.md has no notes for the version in app/package.json"
