"""The programs of the Mac write names decomposed (NFD), job files composed (NFC)."""

import os
import unicodedata

import pytest

from icebrewer import engine, files, source_schema, step_input, storage


def nfc(name):
    return unicodedata.normalize("NFC", name)


def nfd(name):
    return unicodedata.normalize("NFD", name)


def tree(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("id\n1\n")


def listed(root, pattern):
    return [str(p.relative_to(root)) for p in files.matches(root / pattern, root)]


@pytest.mark.parametrize("written", [nfc, nfd])
def test_a_pattern_finds_names_in_either_form(tmp_path, written):
    names = [nfd("매출_1월.csv"), nfc("매출_2월.csv")]
    tree(tmp_path, *("in/" + n for n in names))
    found = listed(tmp_path, written("in/매출_*.csv"))
    # The spelling of the disk, in its order.
    assert found == sorted("in/" + n for n in names)


@pytest.mark.parametrize("name", [nfc, nfd])
def test_wildcards_count_written_characters(tmp_path, name):
    tree(tmp_path, name("가.csv"), name("é.csv"), name("다.csv"))
    assert listed(tmp_path, "?.csv") == sorted(map(name, ["가.csv", "é.csv", "다.csv"]))
    assert listed(tmp_path, nfd("[가-나].csv")) == [name("가.csv")]
    # No part of a decomposed character stands for itself.
    assert listed(tmp_path, nfd("[각].csv")) == []


def test_folders_in_either_form(tmp_path):
    tree(tmp_path, nfc("판매") + "/" + nfd("일월") + "/" + nfd("가.csv"))
    tree(tmp_path, nfd("재고") + "/" + nfc("나.csv"))
    both = sorted(
        [
            nfc("판매") + "/" + nfd("일월") + "/" + nfd("가.csv"),
            nfd("재고") + "/" + nfc("나.csv"),
        ]
    )
    assert listed(tmp_path, "**/?.csv") == both
    one = nfc("판매") + "/" + nfd("일월") + "/" + nfd("가.csv")
    assert listed(tmp_path, "판*/*/*.csv") == [one]


@pytest.mark.parametrize("pattern", ["판매/*.csv", "*/가.csv", "판매/가.csv"])
def test_a_written_name_where_the_disk_tells_the_forms_apart(
    tmp_path, monkeypatch, pattern
):
    # As on Linux, where a name opens in its own spelling alone.
    disk = nfd("판매") + "/" + nfd("가.csv")
    tree(tmp_path, disk)
    exact = os.path.lexists

    def lexists(path):
        folder, name = os.path.split(path)
        return exact(path) and name in os.listdir(folder or ".")

    monkeypatch.setattr(os.path, "lexists", lexists)
    assert listed(tmp_path, pattern) == [disk]


def load(root, path, **source):
    steps = {
        "a": dict(type="file", path=path, **source),
        "t": dict(type="load", inputs=["a"], table="d.t", mode="append"),
    }
    engine.execute({"steps": steps}, root)
    return len(storage.catalog(root).load_table("d.t").scan().to_arrow())


def test_every_file_is_loaded_once(tmp_path):
    tree(tmp_path, "in/" + nfd("매출_1월.csv"), "in/" + nfc("매출_2월.csv"))
    assert load(tmp_path, "in/매출_*.csv", only_new=True) == 2
    assert load(tmp_path, "in/매출_*.csv", only_new=True) == 2
    tree(tmp_path, "in/" + nfd("매출_3월.csv"))
    assert load(tmp_path, "in/매출_*.csv", only_new=True) == 3


def test_the_editor_reads_the_columns(tmp_path):
    tree(tmp_path, nfd("판매") + "/" + nfd("매출.csv"))
    step = dict(type="file", path="판매/매출*.csv")
    assert source_schema.local_schema(tmp_path, step).names == ["id"]


@pytest.mark.parametrize("path", ["매출.csv", "매출*.csv"])
def test_a_large_decomposed_file_is_not_read_without_asking(tmp_path, path):
    (tmp_path / nfd("매출.csv")).write_text("id\n" + "1\n" * 100)
    steps = {"a": {"type": "file", "path": path}}
    assert step_input.small(tmp_path, tmp_path, steps, ["a"], 1000)
    assert not step_input.small(tmp_path, tmp_path, steps, ["a"], 100)
