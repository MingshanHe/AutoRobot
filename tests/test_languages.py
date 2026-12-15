"""Every sentence people can see has a translation in every language, with the same values in it."""
import json
import re
import sys
from pathlib import Path

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import strings  # noqa: E402

LANGS = ["ja", "ko", "zh"]
SCRIPT = {"ja": r"[\u3040-\u30ff\u4e00-\u9fff]", "ko": r"[\uac00-\ud7af]", "zh": r"[\u4e00-\u9fff]"}


@pytest.fixture(scope="module")
def english():
    return strings.collect()


@pytest.mark.parametrize("lang", LANGS)
def test_nothing_is_missing(lang, english):
    words = strings.load(lang)
    assert not sorted(set(english) - set(words))[:20], "run scripts/strings.py"
    assert not sorted(k for k, v in words.items() if k in english and strings.wrong(k, v))[:20]


@pytest.mark.parametrize("lang", LANGS)
def test_the_file_is_in_its_language(lang, english):
    """Most entries contain letters of the language. What stays English are names, units and formulas."""
    words = {k: v for k, v in strings.load(lang).items() if k in english and len(re.findall(r"[a-z]{3,}", k)) > 3}
    left = [k for k, v in words.items() if not re.search(SCRIPT[lang], v)]
    assert len(left) <= 0.01 * len(words), left[:20]


def test_the_english_has_no_key_twice_in_the_files():
    for f in Path(strings.LOCALES).glob("*.json"):
        keys = []
        json.loads(f.read_text(encoding="utf-8"), object_pairs_hook=lambda ps: keys.extend(k for k, _ in ps) or dict(ps))
        assert len(keys) == len(set(keys)), f.name


def test_core_source_has_only_english_text():
    """The text sent to a model and the keys of the dictionaries are English."""
    han = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]")
    bad = [f"{f.relative_to(ROOT)}:{n}" for d in ("autorobot", "modules", "app/renderer/js", "tasks", "library", "printers") for f in (ROOT / d).rglob("*") if f.suffix in (".py", ".js", ".yaml", ".md") and f.name not in ("settings.py", "migrate.py")      # names of the languages, texts of version 0.1
           for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if han.search(line)]
    assert not bad, bad[:30]
