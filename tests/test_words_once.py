"""A key which is defined twice has one of its meanings only, and nobody is told."""

import ast
import json
from collections import Counter
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "icebrewer"


def twice(names):
    return sorted(name for name, count in Counter(names).items() if count > 1)


def doubled(text):
    """The keys which stand twice in one object of a JSON text, and those which
    stand both among the labels and among the raised sentences."""
    found = []

    def keep(pairs):
        found.extend(twice(key for key, _ in pairs))
        return dict(pairs)

    data = json.loads(text, object_pairs_hook=keep)
    return found + sorted(set(data) & set(data.get("raised", {})))


def doubled_in_python(text):
    """The keys which stand twice in one dictionary of a module."""
    return [
        name
        for node in ast.walk(ast.parse(text))
        if isinstance(node, ast.Dict)
        for name in twice(ast.dump(key) for key in node.keys if key is not None)
    ]


@pytest.mark.parametrize("name", ["en.json", "ko.json"])
def test_no_word_is_defined_twice(name):
    assert doubled((PACKAGE / name).read_text(encoding="utf-8")) == []


def test_no_sentence_of_the_server_is_defined_twice():
    assert doubled_in_python((PACKAGE / "i18n.py").read_text(encoding="utf-8")) == []


def test_a_key_defined_twice_is_found():
    assert doubled('{"a": "one", "a": "two", "raised": {}}') == ["a"]
    assert doubled('{"a": "one", "raised": {"a": "two"}}') == ["a"]
    assert doubled('{"raised": {"b": "one", "b": "two"}}') == ["b"]
    assert doubled_in_python('words = {"a": 1, "a": 2}')
