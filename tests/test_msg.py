"""Messages that can be shown in another language: filling, packing for the interface, and the text files for people."""
import json

import pytest

from autorobot import texts
from autorobot.msg import fill, msg, pack, error_text
from autorobot.texts import Texts


def test_fill_in_order_by_position_and_with_plurals():
    assert fill("{} of {}", (3, 12)) == "3 of 12"
    assert fill("{1} before {0}", ("a", "b")) == "b before a"
    assert fill("{0} {0|turn|turns}", (1,)) == "1 turn" and fill("{0} {0|turn|turns}", (2,)) == "2 turns"
    assert fill("{0} {0|turn|turns}", (1.0,)) == "1.0 turn" and fill("{0|turn|turns}", (0,)) == "turns"
    assert fill("{0|a|b}", ("x",)) == "b", "a word that is not a number takes the plural"
    assert fill("{} and {}", (1,)) == "1 and ", "a missing value leaves a gap and never raises"
    assert fill("plain text", ()) == "plain text"


def test_a_message_is_a_string_that_remembers_its_template():
    m = msg("Part {} is in {} pieces", "base", 3)
    assert m == "Part base is in 3 pieces" and isinstance(m, str)
    assert m.key == "Part {} is in {} pieces" and m.args == ("base", 3)
    assert m.wire() == {"k": "Part {} is in {} pieces", "a": ["base", 3]}
    nested = msg("Check {} failed: {}", "x", msg("{} mm", 3))
    assert nested.wire()["a"][1] == {"k": "{} mm", "a": [3]}
    assert msg("{}", object).wire()["a"] == [str(object)], "values that JSON cannot hold become text"


def test_pack_puts_the_translation_data_next_to_the_field():
    out = pack({"message": msg("{} mm", 3), "plain": "text", "items": [{"message": msg("Hi")}], "tr": {"old": {"k": "Old", "a": []}}, "n": 1})
    assert out["message"] == "3 mm" and type(out["message"]) is str
    assert out["tr"] == {"old": {"k": "Old", "a": []}, "message": {"k": "{} mm", "a": [3]}}, "earlier translation data is kept"
    assert out["items"][0]["tr"]["message"]["k"] == "Hi"
    assert "tr" not in pack({"a": "b"})
    json.dumps(out)
    assert pack((msg("x"), 1)) == ["x", 1]


def test_error_text_keeps_the_message_translatable():
    e = ValueError(msg("There is no run {}", "x"))
    assert error_text(e).key == "There is no run {}"
    assert error_text(ValueError("plain")) == "plain" and error_text(KeyError()) == "KeyError"


def test_texts_translate_and_fall_back_to_english(tmp_path, monkeypatch):
    (tmp_path / "zh.json").write_text(json.dumps({"Screw": "螺丝", "Part {} is in {} pieces": "零件 {} 有 {} 块", "Clamps {} mm": "夹紧 {} 毫米"}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(texts, "LOCALES_DIR", tmp_path)
    texts.words.cache_clear()
    zh, en, xx = Texts("zh"), Texts("en"), Texts("xx")
    assert zh("Screw") == "螺丝" and zh("Unknown sentence") == "Unknown sentence", "text without a translation stays English"
    assert zh(msg("Part {} is in {} pieces", "base", 3)) == "零件 base 有 3 块"
    assert zh(msg("Never translated {}", 1)) == "Never translated 1"
    assert en("Screw") == "Screw" and xx("Screw") == "Screw" and xx.words == {}, "a language without a file is English"
    assert zh(msg("Clamps {} mm", 3)) == "夹紧 3 毫米"
    texts.words.cache_clear()


def test_an_empty_language_file_changes_nothing(tmp_path, monkeypatch):
    (tmp_path / "ja.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(texts, "LOCALES_DIR", tmp_path)
    texts.words.cache_clear()
    assert Texts("ja")("Hello") == "Hello"
    texts.words.cache_clear()
