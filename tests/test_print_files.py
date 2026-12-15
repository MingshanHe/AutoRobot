"""Print files (STL, 3MF, parts list, assembly notes), and how a real print turned out."""
import csv
import re
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import pytest
from conftest import passed_version

from autorobot import texts
from autorobot.sdk import ActionError

CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")
NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}


@pytest.fixture
async def done(manager):
    """(project, version) of a finished swing link, as if the user had made it."""
    p, v = await passed_version(manager)
    return p["id"], v["run"], v["n"]


def folder(m, d) -> "Path":  # noqa: F821
    return m.store.version_dir(*d) / "print"


def report(m, d, check):
    return next(x for x in m.store.reports(*d) if x["check"] == check)


async def test_the_print_package(manager, done):
    out = await manager.act(*done, "print-files.export", {})
    d = folder(manager, done)
    assert out["files"] == ["print/base.stl", "print/link.stl", "print/plate.3mf", "print/BOM.csv", "print/Assembly.md"] and {f.name for f in d.iterdir()} == {Path(f).name for f in out["files"]}
    with zipfile.ZipFile(d / "plate.3mf") as z:
        assert {"3D/3dmodel.model", "[Content_Types].xml"} <= set(z.namelist())
        root = ET.fromstring(z.read("3D/3dmodel.model"))
    zs = [float(x.get("z")) for x in root.iterfind(".//m:vertex", NS)]
    assert len(root.findall(".//m:object", NS)) == 2 and min(zs) == pytest.approx(0, abs=1e-4), "every part lies on the bed"
    rows = list(csv.reader((d / "BOM.csv").read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0] == ["Type", "Item", "Qty", "Notes"]
    printed = [r for r in rows[1:] if r[0] == "Printed part"]
    assert [(r[2], r[3].split(",")[0]) for r in printed] == [("1", "base.stl"), ("1", "link.stl")] and printed[0][3].endswith(" g")
    screws = {r[1]: r[2] for r in rows if r[0] == "Standard part" and "screw" in r[1]}
    assert screws == {"M2×8 screw": "4", "M2×6 screw": "4"}, "the upright is 5 mm and the screw goes 4 mm in; the link is 4 mm and goes 3 mm in"
    text = (d / "Assembly.md").read_text(encoding="utf-8")
    assert text.startswith("# ") and "## Assembly" in text and re.search(r"1\. Put \w[\w ]* on the table\.", text) and "| base.stl | 1 |" in text and "Fasten servo with 4 × M2×8" in text and re.search(r"fasten \w[\w ]* with 4 × M2×6", text)
    assert "Its tolerances are estimates." in text, "the sample printer profile has no measured tolerances"
    assert (d / "base.stl").stat().st_size > 1000


async def test_the_files_are_in_english_and_the_notes_follow_the_interface_language(manager, done, monkeypatch, tmp_path):
    (tmp_path / "zh.json").write_text('{"Assembly": "Zu zhuang", "Printed part": "Da yin jian", "Qty": "Shu liang"}', encoding="utf-8")
    monkeypatch.setattr(texts, "LOCALES_DIR", tmp_path)
    texts.words.cache_clear()

    async def export(language):
        manager.settings.set("language", language)
        out = await manager.act(*done, "print-files.export", {})
        return {f.name: f.read_bytes() for f in folder(manager, done).iterdir()}, out
    en, out = await export("en")
    zh, _ = await export("zh")
    xx, _ = await export("xx")
    assert not CJK.search((en["BOM.csv"] + en["Assembly.md"]).decode("utf-8-sig")), "no Chinese in the English files"
    assert b"Zu zhuang" in zh["Assembly.md"] and b"Da yin jian" in zh["BOM.csv"] and b"## Assembly" in en["Assembly.md"]
    assert xx["Assembly.md"] == en["Assembly.md"], "a language without a word list falls back to English"
    assert set(en) == set(zh) and all(en[k] == zh[k] for k in en if k.endswith(".stl")), "the geometry does not depend on the language"
    assert [r[2] for r in csv.reader(zh["BOM.csv"].decode("utf-8-sig").splitlines())][1:] == [r[2] for r in csv.reader(en["BOM.csv"].decode("utf-8-sig").splitlines())][1:]
    texts.words.cache_clear()


async def test_exporting_again_leaves_the_same_files(manager, done):
    a = await manager.act(*done, "print-files.export", {})
    first = {f.name: f.read_bytes() for f in folder(manager, done).iterdir() if f.suffix != ".3mf"}
    b = await manager.act(*done, "print-files.export", {})
    assert a["files"] == b["files"] and {f.name: f.read_bytes() for f in folder(manager, done).iterdir() if f.suffix != ".3mf"} == first
    assert [e["action"] for e in manager.store.events(done[0], done[1]) if e["kind"] == "action"] == ["print-files.export"] * 2


async def test_recording_a_real_print(manager, done):
    await manager.act(*done, "print-files.record", {"result": "A part broke", "part": "link", "notes": "snapped at the hole"})
    r = report(manager, done, "print-files.print_result")
    assert r["status"] == "fail" and "snapped at the hole" in r["items"][0]["message"] and r["items"][0]["where"] == {"part": "link"}
    assert manager.store.version(*done)["status"] == "pass", "a failed print does not change the verdict of the automatic checks"
    await manager.act(*done, "print-files.record", {"result": "It all fits", "minutes": 70, "mass_g": "31.5"})
    r = report(manager, done, "print-files.print_result")
    assert r["status"] == "pass" and r["metrics"] == {"minutes": 70.0, "mass_g": 31.5} and r["summary"] == "It all fits"
    assert manager.store.extra(*done)["print"]["result"] == "It all fits"


@pytest.mark.parametrize("values, why", [
    ({}, "Fill in “Result”"), ({"result": "Maybe"}, "has no option Maybe"), ({"result": "It all fits", "x": 1}, "No such fields: x"), ({"result": "It all fits", "minutes": "abc"}, "must be a number"),
])
async def test_a_record_with_mistakes_is_refused(manager, done, values, why):
    with pytest.raises(ActionError, match=why):
        await manager.act(*done, "print-files.record", values)
    assert "print" not in manager.store.extra(*done)
