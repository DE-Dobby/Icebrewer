"""Jobs without the new keys behave as they did before the new steps.

The package at the commit they are based on runs the same jobs in its own
process. Everything a user can see is compared.
"""

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

BASE = "20ae487"
ROOT = Path(__file__).parents[1]

ORDERS = "order_id,customer_id,amount,note,at\n" + "".join(
    f"{i % 40},{i % 7},{i * 3 % 101}.5,n{i % 3},2024-0{1 + i % 9}-01\n"
    for i in range(200)
)
CUSTOMERS = "customer_id,grade,note\n" + "".join(
    f"{i},{'AB'[i % 2]},c{i}\n" for i in range(6)
)
MORE = "order_id,customer_id,amount,note,at\n900,1,1.5,x,2024-01-01\n"

JOBS = {
    "steps": """# kept comment
collect:
  orders: orders.csv
  more: more.csv
  customers: customers.csv
transform:
  both:
    union: [orders, more]
  kept:
    from: both
    filter: amount > 3   # trailing
  one:
    from: kept
    dedupe: order_id
  joined:
    join: [one, customers]
    by: customer_id
    how: full
  summary:
    from: joined
    group_by: grade, note
    metrics:
      total: sum(amount)
      orders: count(*)
      latest: max(at)
serve:
  shop.summary:
    from: summary
    mode: overwrite
    check:
      min_rows: 1
      range: {total: [0, null]}
""",
    "upsert": """collect:
  orders: orders.csv
transform:
  one: {from: orders, dedupe: order_id}
  cast:
    from: one
    sql: |
      SELECT order_id, amount * 2 AS "Double Amount", note FROM one
  totals:
    from: cast
    group_by: note
    metrics: {n: count(*)}
serve:
  shop.orders: {from: cast, mode: upsert, key: order_id, check: {unique: order_id}}
  shop.append: {from: totals, mode: append}
""",
}

# The one thing a run of an old job says in addition since: how many columns
# each of its steps gave, which the run history shows.
COLUMNS = {
    "steps": dict(
        orders=5, more=5, customers=3, both=5, kept=5, one=5, joined=7, summary=5,
        verify=5, publish=5,
    ),
    "upsert": dict(orders=5, one=5, cast=3, totals=2, verify=3, publish=3, publish_2=2),
}

SCRIPT = r"""
import json, sys
from pathlib import Path
import icebrewer
from icebrewer import engine, export, jobs, lineage, pipeline, resume, storage

root = Path(sys.argv[1])
out = {}
for name in sys.argv[2:]:
    path = root / f"{name}.yaml"
    text = path.read_text()
    editor = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    doc = pipeline.compile_graph(pipeline.parse(text))
    record = out[name] = dict(editor=editor, steps=doc["steps"])
    record["unchanged"] = pipeline.render(text, editor)
    record["written"] = pipeline.render("{}", editor)
    edited = json.loads(json.dumps(editor))
    for step in edited.values():
        if step["type"] == "aggregate":
            step["metrics"] += "\nmore: count(*)"
        if step["type"] == "dedupe":
            step["key"] = "customer_id"
    record["edited"] = pipeline.render(text, edited)
    record["signatures"] = {k: resume.signature(doc["steps"], k) for k in doc["steps"]}
    runs = []
    for number in range(2):
        result = engine.execute(doc, root, run_id=f"{name}-{number}")
        for step in result["steps"].values():
            for field in ("started", "finished", "duration", "preview", "lineage"):
                step.pop(field, None)
            for field in ("snapshot", "sample_snapshot"):
                step.pop(field, None)
        result.pop("sources")
        runs.append(result)
    record["runs"] = runs
    report = lineage.run(root, path)
    record["lineage"] = {k: report[k] for k in ("steps", "tables", "missing")}
    cat = storage.catalog(root)
    record["exports"], record["history"] = {}, {}
    for step in doc["steps"].values():
        if step["type"] != "load":
            continue
        table = cat.load_table(step["table"])
        target = root / "out.csv"
        with target.open("w+b") as stream:
            export.write(root, step["table"], stream, ".csv")
        head, *rows = target.read_text().splitlines()
        record["exports"][step["table"]] = [head, *sorted(rows)]
        record["history"][step["table"]] = [
            str(table.schema()),
            [
                [s.summary.operation.value, s.summary.get("total-records")]
                for s in table.snapshots()
            ],
        ]
out["package"] = str(Path(icebrewer.__file__).resolve().parents[1])
print(json.dumps(out, sort_keys=True, default=str))
"""


def base_package(folder):
    try:
        archive = subprocess.run(
            ["git", "archive", BASE, "icebrewer"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"Commit {BASE} is not in this checkout")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")
    return folder


def observe(package, project, name):
    project.mkdir()
    for file, text in (
        ("orders.csv", ORDERS),
        ("customers.csv", CUSTOMERS),
        ("more.csv", MORE),
        (f"{name}.yaml", JOBS[name]),
    ):
        (project / file).write_text(text)
    script = project.parent / f"{project.name}.py"
    script.write_text(SCRIPT)
    result = subprocess.run(
        [sys.executable, str(script), str(project), name],
        cwd=project,
        env=dict(os.environ, PYTHONPATH=str(package), PYTHONDONTWRITEBYTECODE="1"),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    # Only the folder differs between the two projects.
    return result.stdout.replace(str(project), "PROJECT")


@pytest.mark.parametrize("name", list(JOBS))
def test_old_jobs_are_unchanged(tmp_path, name):
    old = observe(base_package(tmp_path / "base"), tmp_path / "old", name)
    new = observe(ROOT, tmp_path / "new", name)
    old, new = json.loads(old), json.loads(new)
    assert old.pop("package") == str((tmp_path / "base").resolve())
    assert new.pop("package") == str(ROOT.resolve())
    old, new = old[name], new[name]
    for run in new["runs"]:
        said = {k: step.pop("columns") for k, step in run["steps"].items()}
        assert said == COLUMNS[name]
    for field in old:
        assert new[field] == old[field], field
    assert new.keys() == old.keys()
