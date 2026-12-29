"""The examples shown beside the names of functions are real ones."""

import json
import re
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from datafusion import SessionContext

SOURCE = Path(__file__).parents[1] / "web/src/code/help.ts"
FOUND = re.findall(
    r'^  "([\w.]+)": help\(".*?", \(\) => t\("\w+"\), (".*")\),$',
    SOURCE.read_text(encoding="utf-8"),
    re.M,
)
EXAMPLES = {name: json.loads(example) for name, example in FOUND}

TABLE = pa.table(
    {
        "id": [1, 2],
        "city": ["Seoul", "Busan"],
        "amount": [120, 30],
        "memo": [" a gift ", None],
        "code": ["a-1", "b-2"],
        "phone": ["010-1", "02-2"],
        "qty": [1, 0],
        "ordered_at": pa.array([0, 86400], pa.timestamp("s")),
    }
)


def test_the_list_is_read():
    assert len(EXAMPLES) > 60


@pytest.mark.parametrize("name", [n for n in EXAMPLES if n.startswith("sql.")])
def test_sql_example_runs(name):
    session = SessionContext()
    session.register_record_batches("t", [TABLE.to_batches()])
    example = EXAMPLES[name]
    session.sql(f"select {example} from t").collect()


@pytest.mark.parametrize("name", [n for n in EXAMPLES if n.startswith("py")])
def test_arrow_example_runs(name):
    if "to_pandas" in name:
        pytest.importorskip("pandas")
    # The four columns the examples of renaming name.
    table = TABLE.select(["id", "city", "amount", "memo"])
    eval(EXAMPLES[name], dict(table=table, pc=pc))


@pytest.mark.parametrize("name", [n for n in EXAMPLES if n.startswith("pandas.")])
def test_frame_example_runs(name):
    pytest.importorskip("pandas")
    eval(EXAMPLES[name], dict(df=TABLE.to_pandas()))
