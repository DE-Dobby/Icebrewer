"""What a tried step says about where it failed."""

import pyarrow as pa
import pytest

from icebrewer import python_assist, python_consent, step_action
from icebrewer.i18n import translate_error


@pytest.fixture(autouse=True)
def own_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@pytest.fixture
def root(tmp_path):
    folder = tmp_path.resolve() / "project"
    (folder / "code").mkdir(parents=True)
    (folder / "code" / "step.py").write_text("def run(orders):\n    return orders\n")
    (folder / "orders.csv").write_text("id,name\n1,a\n2,b\n3,c\n")
    python_consent.enable(folder, {})
    return folder


STEPS = {
    "orders": {"type": "file", "path": "orders.csv"},
    "made": {"type": "python", "code": "code/step.py", "inputs": ["orders"]},
}


def tried(root, text, approve=True):
    from icebrewer import python_step

    path = root / "code" / "step.py"
    python_consent.enable(root, python_step.code_files(path, root))
    ask = dict(op="try", doc={"steps": STEPS}, step="made", text=text)
    return python_assist.request(root, root, ask)


@pytest.mark.parametrize(
    "line",
    [
        "orders['zz']",
        "orders.column('zz')",
        "orders.select(['zz'])",
        "orders.drop_columns(['zz'])",
    ],
)
def test_a_missing_column_of_a_table(root, line):
    found = tried(root, f"def run(orders):\n    {line}\n")
    assert found["missing_column"] == "zz"
    assert (found["error_file"], found["line"]) == ("code/step.py", 2)


@pytest.mark.parametrize(
    "line",
    ["df['zz']", "df[['id', 'zz']]", "df.drop(columns=['zz'])", "df.groupby('zz')"],
)
def test_a_missing_column_of_a_dataframe(root, line):
    pytest.importorskip("pandas")
    found = tried(
        root, f"def run(orders):\n    df = orders.to_pandas()\n    {line}\n"
    )
    assert found["missing_column"] == "zz"


@pytest.mark.parametrize(
    "line",
    [
        "{}['zz']",
        "raise KeyError('zz')",
        "orders.to_pylist()[0]['zz']",
    ],
)
def test_another_key_error_names_no_column(root, line):
    found = tried(root, f"def run(orders):\n    {line}\n")
    assert found["type"] == "KeyError" and "missing_column" not in found


def test_what_came_back_when_it_was_no_table(root):
    assert tried(root, "def run(orders):\n    pass\n")["returned"] == "NoneType"
    assert tried(root, "def run(orders):\n    return [1]\n")["returned"] == "list"


def test_the_file_of_the_line_and_a_traceback_without_folders(root):
    (root / "code" / "helper.py").write_text("def fail(t):\n    return t['zz']\n")
    found = tried(
        root, "from helper import fail\ndef run(orders):\n    return fail(orders)\n"
    )
    assert (found["error_file"], found["line"]) == ("code/helper.py", 2)
    assert found["missing_column"] == "zz"
    said = found["output"]
    assert 'File "code/step.py", line 3' in said and str(root) not in said
    assert 'File "/' not in said, said


@pytest.mark.parametrize("sample", [None, 2])
def test_the_effect_of_a_step_on_the_first_rows(root, sample):
    steps = {
        "orders": STEPS["orders"],
        "kept": {"type": "filter", "inputs": ["orders"], "condition": "id > 0"},
    }
    body = dict(want="effect", steps=steps, key="kept", load=True)
    if sample:
        body["sample"] = sample
    found = step_action.request(root, root, body)
    assert found["rows_in"] == [sample or 3]
    assert found["partial"] is bool(sample)


@pytest.mark.parametrize(
    "message",
    [
        "Python error in code/a.py line 3: AttributeError: 'NoneType' object has no "
        "attribute 'strip'. Inputs: orders (2 rows, 2 columns)",
        "made: Python error in code/a.py line 3: KeyError: 'x; y'. Inputs: a (1 rows, "
        "1 columns)",
        "Python error in code/a.py line 3: SyntaxError: invalid syntax",
    ],
)
def test_python_words_stay_when_a_message_is_translated_again(message):
    once = translate_error(message, "ko")
    assert translate_error(once, "ko") == once
    assert "입력 데이터" not in once


def test_tallies_of_the_text_columns_a_step_made():
    from icebrewer import step_action

    had = pa.table({"name": ["a"] * 60})
    made = pa.table(
        {
            "name": ["a"] * 60,  # an input has it
            "size": pa.array(["big"] * 30 + ["mid"] * 20 + [None] * 10).dictionary_encode(),
            "many": [str(i) for i in range(60)],
            "count": [1] * 60,
            "one": ["x"] * 60,
            "six": [c for c in "abcdef" for _ in range(10)],
            "fourth": ["y"] * 60,
        }
    )
    found = step_action.tallies([had], made)
    assert list(found) == ["size", "one", "six"]
    assert found["size"] == {
        "values": [["big", 30], ["mid", 20], [None, 10]],
        "other": 0,
    }
    assert found["six"]["other"] == 10 and len(found["six"]["values"]) == 5
