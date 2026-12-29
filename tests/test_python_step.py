"""The Python step: a function in a file of the project makes one table."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from http.client import HTTPConnection
from types import SimpleNamespace

import psutil
import pyarrow as pa
import pytest

from icebrewer import (
    export,
    jobs,
    lineage,
    memory,
    pipeline,
    preview,
    python_assist,
    python_consent,
    python_step,
    resume,
    server,
    storage,
)
from icebrewer.i18n import translate_error


@pytest.fixture(autouse=True)
def own_switch(tmp_path, monkeypatch):
    """Each test starts with nothing allowed."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "project"
    (folder / "code").mkdir(parents=True)
    return folder.resolve()


def write(root, body, name="code/step.py"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def allow(root, name="code/step.py"):
    path = root / name
    python_consent.enable(root, python_step.code_files(path, root))


def call(root, body, table=None, *, allowed=True, **step):
    """Run ``body`` on one table, or on ``table`` pairs."""
    write(root, body)
    if allowed:
        allow(root)
    if table is None:
        table = pa.table({"id": [1, 2], "name": ["a", "b"]})
    if isinstance(table, pa.Table):
        table = [("orders", table)]
    notes = []
    result, output = python_step.run(
        dict(code="code/step.py", **step), table, base=root, project=root, notes=notes
    )
    return result, output, notes


def failure(root, body, table=None, **step):
    with pytest.raises(python_step.PythonError) as found:
        call(root, body, table, **step)
    return found.value


SAME = "def run(orders):\n    return orders\n"
# Writes a file where it runs, also when it is only imported.
MARKS = "open('ran', 'w').close()\ndef run(orders):\n    return orders\n"
UPPER = "def run(orders):\n    return orders.select(['name'])\n"


def job(root, code="code/step.py", more=""):
    (root / "orders.csv").write_text("id,name,qty\n1,a,3\n2,b,4\n")
    (root / "job.yaml").write_text(
        "collect:\n"
        "  orders: {path: orders.csv}\n"
        "transform:\n"
        f"  made: {{python: {code}, from: orders{more}}}\n"
        "serve:\n"
        "  shop.out: {from: made, mode: overwrite}\n"
    )
    return root / "job.yaml"


# The switch


def test_off_by_default_and_nothing_runs(root):
    write(root, MARKS)
    definition = job(root)
    report = preview.run(root, definition, 10)
    assert not report["ok"] and "switched off" in report["errors"][0]
    with pytest.raises(ValueError, match="switched off"):
        jobs.run(root, definition)
    found = lineage.run(root, definition)
    assert "unknown" in json.dumps(found, default=str)
    python_assist.request(root, root, dict(op="state"))
    python_assist.request(
        root, root, dict(op="complete", text=MARKS + "\norders.", line=5, column=7)
    )
    assert not (root / "ran").exists()


def test_a_file_changed_elsewhere_asks_again(root):
    write(root, SAME)
    allow(root)
    call(root, SAME, allowed=False)
    write(root, MARKS)
    with pytest.raises(python_step.NotAllowedError, match="changed outside the editor"):
        python_step.run(
            dict(code="code/step.py"),
            [("orders", pa.table({"a": [1]}))],
            base=root,
            project=root,
        )
    assert not (root / "ran").exists()


def test_a_file_beside_the_code_needs_allowing_too(root):
    call(root, SAME)
    write(root, "x = 1\n", "code/helper.py")
    with pytest.raises(python_step.NotAllowedError, match="code/helper.py"):
        call(root, SAME, allowed=False)


def test_the_editor_keeps_what_was_allowed(root):
    write(root, SAME)
    allow(root)
    read = python_assist.request(root, root, dict(op="read", code="code/step.py"))
    saved = python_assist.request(
        root,
        root,
        dict(op="save", code="code/step.py", text=MARKS, sha256=read["sha256"]),
    )
    assert saved["sha256"] != read["sha256"]
    call(root, MARKS, allowed=False)
    # A change made elsewhere is neither written over nor allowed by a save.
    write(root, SAME + "# changed elsewhere\n")
    with pytest.raises(ValueError, match="changed since it was opened"):
        python_assist.request(
            root,
            root,
            dict(op="save", code="code/step.py", text=MARKS, sha256=saved["sha256"]),
        )
    found = python_assist.request(root, root, dict(op="read", code="code/step.py"))
    python_assist.request(
        root,
        root,
        dict(op="save", code="code/step.py", text=UPPER, sha256=found["sha256"]),
    )
    with pytest.raises(python_step.NotAllowedError):
        call(root, UPPER, allowed=False)


def test_content_which_was_allowed_stays_allowed(root):
    write(root, SAME)
    allow(root)
    write(root, MARKS)
    allow(root)
    # An earlier version put back, as a restore does, is not asked about again.
    write(root, SAME)
    call(root, SAME, allowed=False)
    step = dict(type="python", code="code/step.py")
    listed, _ = python_assist.files(root, [(root, {"a": step})])
    assert [item["approved"] for item in listed] == [True]
    # Content which was never allowed is, and so is everything once switched off.
    write(root, UPPER)
    with pytest.raises(python_step.NotAllowedError, match="changed outside"):
        call(root, UPPER, allowed=False)
    python_consent.disable(root)
    python_consent.enable(root, {})
    write(root, SAME)
    with pytest.raises(python_step.NotAllowedError):
        call(root, SAME, allowed=False)


def test_the_switch_belongs_to_one_folder(root, tmp_path):
    call(root, SAME)
    copy = tmp_path / "received"
    write(copy, SAME)
    with pytest.raises(python_step.NotAllowedError, match="switched off"):
        python_step.run(dict(code="code/step.py"), [], base=copy, project=copy)


# Where the code may be


@pytest.mark.parametrize(
    "code, said",
    [
        ("../outside.py", "outside the project"),
        ("code/../../outside.py", "outside the project"),
        ("/etc/step.py", "relative path"),
        ("code/step.txt", "relative path"),
        ("", "name a .py file"),
    ],
)
def test_a_path_outside_the_project(root, code, said):
    write(root.parent, SAME, "outside.py")
    with pytest.raises(ValueError, match=said):
        python_step.code_file(root, root, code)


def test_symbolic_links(root):
    write(root.parent, SAME, "elsewhere/step.py")
    (root / "code" / "step.py").symlink_to(root.parent / "elsewhere" / "step.py")
    with pytest.raises(ValueError, match="symbolic link"):
        python_step.code_file(root, root, "code/step.py")
    (root / "linked").symlink_to(root.parent / "elsewhere", target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic link"):
        python_step.code_file(root, root, "linked/step.py")
    write(root, SAME, "code/real.py")
    with pytest.raises(ValueError, match="symbolic link beside the code"):
        python_step.code_files(root / "code" / "real.py", root)


# Running


def test_settings_run_date_and_a_column(root):
    body = (
        "from datetime import date\n"
        "from typing import Literal\n"
        "from icebrewer import Column\n"
        "def run(orders, factor: int = 2, note: str = 'x', flag: bool = False,\n"
        "        day: date = date(2024, 1, 1), column: Column = 'id',\n"
        "        way: Literal['up', 'down'] = 'up', run_date=None):\n"
        "    print(factor, note, flag, day, column, way, run_date)\n"
        "    return orders.select([column])\n"
    )
    write(root, body)
    allow(root)
    result, output = python_step.run(
        dict(code="code/step.py", settings={"factor": 3, "column": "name"}),
        [("orders", pa.table({"id": [1], "name": ["a"]}))],
        base=root,
        project=root,
        run_date="2026-01-02",
    )
    assert result.column_names == ["name"]
    assert output == "3 x False 2024-01-01 name up 2026-01-02\n"


@pytest.mark.parametrize(
    "settings, said",
    [
        ({"nothing": 1}, "has no setting nothing"),
        ({"factor": "3"}, "another kind of value"),
        ({"factor": True}, "another kind of value"),
        ({"column": "missing"}, "no input has"),
    ],
)
def test_settings_which_do_not_fit(root, settings, said):
    body = (
        "from icebrewer import Column\n"
        "def run(orders, factor: int = 2, column: Column = 'id'):\n"
        "    return orders\n"
    )
    with pytest.raises(ValueError, match=said):
        call(root, body, settings=settings)


def test_several_inputs_keep_their_order(root):
    body = "def run(left, right):\n    print(left.column_names, right.column_names)\n    return left\n"
    pairs = [("a", pa.table({"x": [1]})), ("b", pa.table({"y": [2]}))]
    _, output, _ = call(root, body, pairs)
    assert output == "['x'] ['y']\n"
    with pytest.raises(ValueError, match="takes 2 input"):
        call(root, body, pairs[:1])


def test_an_endless_loop(root):
    started = time.monotonic()
    error = failure(
        root, "def run(orders):\n    while True:\n        pass\n", time_limit=1
    )
    assert "ran longer than 1 seconds" in str(error)
    assert time.monotonic() - started < 15


def test_a_stop_ends_it(root):
    started = time.monotonic()

    def stop():
        if time.monotonic() - started > 1:
            raise memory.Stopped

    with pytest.raises(memory.Stopped), memory.until(stop):
        call(root, "def run(orders):\n    import time\n    time.sleep(60)\n")
    assert time.monotonic() - started < 15


def test_huge_output(root):
    body = "def run(orders):\n    for i in range(100000):\n        print('line', i)\n    return orders\n"
    result, output, _ = call(root, body)
    assert result.num_rows == 2
    assert len(output) < 70_000
    assert output.startswith("line 0\n") and output.endswith("line 99999\n")
    assert "left out" in output


@pytest.mark.parametrize(
    "body, said",
    [
        ("    exit()", "the code called exit()"),
        ("    import sys\n    sys.exit(3)", "the code called exit()"),
        ("    import os\n    os._exit(4)", "without a result (exit status 4)"),
        ("    import os, signal\n    os.kill(os.getpid(), signal.SIGKILL)", "-9"),
        ("    return 1", "must return one table"),
        ("    return None", "must return one table"),
    ],
)
def test_code_which_gives_no_table(root, body, said):
    assert said in str(failure(root, f"def run(orders):\n{body}\n"))


def test_exit_while_the_file_is_read(root):
    assert "called exit()" in str(failure(root, "exit()\ndef run(orders):\n    pass\n"))


def gone(pid):
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.mark.parametrize("session", [False, True])
@pytest.mark.parametrize("end", ["return orders", "raise ValueError('no')"])
def test_no_process_is_left_behind(root, session, end):
    body = (
        "import subprocess\n"
        "def run(orders):\n"
        f"    child = subprocess.Popen(['sleep', '60'], start_new_session={session})\n"
        "    print(child.pid)\n"
        f"    {end}\n"
    )
    try:
        _, output, _ = call(root, body)
    except python_step.PythonError as error:
        output = error.details["output"]
    pid = int(output.split()[0])
    for _ in range(100):
        if gone(pid):
            break
        time.sleep(0.05)
    assert gone(pid)


def test_an_error_says_where_and_what_it_saw(root):
    body = "def run(orders):\n    total = 0\n    t = None\n    return t.num_rows\n"
    error = failure(root, body)
    assert str(error).startswith("Python error in code/step.py line 4: AttributeError:")
    assert str(error).endswith("Inputs: orders (2 rows, 2 columns)")
    assert error.details["line"] == 4
    assert error.details["locals"]["t"] == "None"
    assert error.details["locals"]["total"] == "0"
    assert "return t.num_rows" in error.details["output"]
    assert "python_child" not in error.details["output"]
    assert translate_error(str(error), "ko").startswith("code/step.py 4번째 줄에서")


def test_a_missing_package_is_named(root):
    error = failure(root, "import sklearn_not_here\ndef run(orders):\n    pass\n")
    assert "needs the package sklearn_not_here" in str(error)
    assert "-m pip install sklearn_not_here" in str(error)


def test_memory_of_the_process_counts(root):
    body = (
        "import time\n"
        "def run(orders):\n"
        "    held = bytearray(10**9)\n"
        "    held[::4096] = b'x' * len(held[::4096])\n"
        "    time.sleep(30)\n"
    )
    limit = psutil.Process().memory_info().rss + 3 * 10**8
    with memory.override(f"{limit // 10**6}MB"), memory.monitor(root):
        with pytest.raises(memory.LimitExceeded):
            call(root, body)


# Tables and types


def test_no_rows(root):
    empty = pa.table(
        {"id": pa.array([], pa.int64()), "name": pa.array([], pa.string())}
    )
    result, _, _ = call(root, SAME, empty)
    assert result.schema == empty.schema and result.num_rows == 0


@pytest.mark.parametrize(
    "body, said",
    [
        (
            "    import pyarrow as pa\n    return pa.table([[1], [2]], names=['a', 'a'])",
            "a column name twice: a",
        ),
        (
            "    import pyarrow as pa\n    return pa.table([[1]], names=[''])",
            "needs a name",
        ),
        (
            "    import pyarrow as pa\n    return pa.table({})",
            "has no columns",
        ),
    ],
)
def test_column_names_of_a_result(root, body, said):
    assert said in str(failure(root, f"def run(orders):\n{body}\n"))


def test_names_in_other_languages(root):
    write(root, "def run(주문):\n    print(주문.column_names)\n    return 주문\n", "code/정리.py")
    allow(root, "code/정리.py")
    table = pa.table({"주문 번호": [1], "메모": ["환불"]})
    result, output = python_step.run(
        dict(code="code/정리.py"), [("주문", table)], base=root, project=root
    )
    assert result.equals(table)
    assert output == "['주문 번호', '메모']\n"


def typed():
    return pa.table(
        {
            "whole": pa.array([1, None, 2**53 - 1], pa.int64()),
            "money": pa.array([Decimal("1.50"), None, Decimal("2.25")], pa.decimal128(20, 2)),
            "day": pa.array([date(2024, 1, 2), None, date(2024, 3, 4)]),
            "at": pa.array(
                [datetime(2024, 1, 2, 3, 4, tzinfo=timezone.utc), None, None],
                pa.timestamp("us", "Asia/Seoul"),
            ),
            "empty": pa.array([None, None, None], pa.string()),
        }
    )


def test_arrow_keeps_every_type(root):
    result, _, notes = call(root, SAME, typed())
    assert result.equals(typed()) and not notes


@pytest.mark.parametrize("annotated", [False, True])
def test_pandas_keeps_types_or_says_so(root, annotated):
    pytest.importorskip("pandas")
    body = (
        "import pandas as pd\ndef run(t: pd.DataFrame):\n    return t\n"
        if annotated
        else "def run(t):\n    return t.to_pandas()\n"
    )
    table = typed()
    if not annotated:
        # Without the annotation pandas reads large numbers as approximate ones.
        table = table.set_column(0, "whole", pa.array([1, None, 2], pa.int64()))
    result, _, notes = call(root, body, table)
    assert result.equals(table)
    assert any("whole" in n for n in notes) != annotated


def test_pandas_which_would_lose_digits_is_refused(root):
    pytest.importorskip("pandas")
    table = pa.table({"whole": pa.array([2**53 + 1, None], pa.int64())})
    # Unchanged, it comes back from the input itself, with every digit.
    result, _, _ = call(root, "def run(t):\n    return t.to_pandas()\n", table)
    assert result.column("whole").to_pylist() == [2**53 + 1, None]
    body = "def run(t):\n    df = t.to_pandas()\n    df['whole'] = df.whole / 2\n    return df\n"
    assert "too large to keep their digits" in str(failure(root, body, table))


@pytest.mark.parametrize(
    "body, said",
    [
        ("t.set_index('id')", "reset_index"),
        ("t.rename(columns={'id': 'name'})", "a column name twice"),
        ("t.rename(columns={'id': 1})", "a name which is text"),
        ("pd.DataFrame({'x': [1, 'a']})", "different types"),
    ],
)
def test_pandas_results_which_are_no_table(root, body, said):
    pytest.importorskip("pandas")
    code = f"import pandas as pd\ndef run(t: pd.DataFrame):\n    return {body}\n"
    assert said in str(failure(root, code))


# The whole job


def test_run_preview_history_export_and_resume(root):
    write(
        root,
        "def run(orders, factor: int = 1):\n"
        "    print('seen', orders.num_rows)\n"
        "    return orders\n",
    )
    allow(root)
    definition = job(root, more=", settings: {factor: 2}")
    report = preview.run(root, definition, 1)
    assert report["ok"], report["errors"]
    assert report["steps"]["made"]["output"] == "seen 1\n"
    assert preview.run(root, definition, None, against=definition)["ok"]
    result = jobs.run(root, definition)
    assert result["steps"]["made"]["output"] == "seen 2\n"
    assert "seen 2" not in json.dumps(jobs.logs(root, "job"), default=str)
    export.export_file(root, "shop.out", root / "out.csv")
    assert (root / "out.csv").read_text().count("\n") == 3

    steps = pipeline.compile_graph(pipeline.parse(definition.read_text()))["steps"]
    before = resume.signature(steps, "made", root)
    write(root, "def run(orders, factor: int = 1):\n    return orders\n")
    assert resume.signature(steps, "made", root) != before


def test_two_steps_with_one_file_and_parallel(root):
    write(root, "def run(t, factor: int = 1):\n    print(factor)\n    return t\n")
    allow(root)
    (root / "orders.csv").write_text("id\n1\n")
    (root / "job.yaml").write_text(
        "collect:\n  orders: {path: orders.csv}\n"
        "transform:\n"
        "  one: {python: code/step.py, from: orders, settings: {factor: 1}}\n"
        "  two: {python: code/step.py, from: orders, settings: {factor: 2}}\n"
        "serve:\n"
        "  shop.one: {from: one, mode: overwrite}\n"
        "  shop.two: {from: two, mode: overwrite}\n"
    )
    result = jobs.run(root, root / "job.yaml", parallel=2)
    assert result["steps"]["one"]["output"] == "1\n"
    assert result["steps"]["two"]["output"] == "2\n"
    for name in ("shop.one", "shop.two"):
        assert storage.catalog(root).load_table(name).scan().to_arrow().num_rows == 1


def test_the_yaml_keeps_its_form():
    text = (
        "collect:\n  orders: {path: orders.csv}\n"
        "transform:\n"
        "  made: {python: code/a.py, from: orders, settings: {day: 2024-01-02, n: 3},"
        " time_limit: 5}\n"
        "serve:\n  shop.out: {from: made, mode: overwrite}\n"
    )
    steps = pipeline.compile_graph(pipeline.parse(text))["steps"]
    assert steps["made"] == dict(
        type="python",
        code="code/a.py",
        inputs=["orders"],
        settings={"day": "2024-01-02", "n": 3},
        time_limit=5,
    )
    again = pipeline.compile_graph(pipeline.parse(pipeline.render(text, steps)))
    assert again["steps"] == steps


def test_incremental_refuses_a_python_step():
    text = (
        "collect:\n  orders: {connection: db, table: t, incremental: at}\n"
        "transform:\n  made: {python: code/a.py, from: orders}\n"
        "serve:\n  shop.out: {from: made, mode: upsert, key: id}\n"
    )
    with pytest.raises(ValueError, match="made"):
        from icebrewer import engine

        engine.order(pipeline.compile_graph(pipeline.parse(text))["steps"])


# What the screens ask


def test_try_without_saving(root):
    write(root, SAME)
    definition = job(root)
    steps = pipeline.compile_graph(pipeline.parse(definition.read_text()))["steps"]
    ask = dict(
        op="try",
        doc={"steps": steps},
        step="made",
        text="def run(orders):\n    return orders.select(['name'])\n",
    )
    refused = python_assist.request(root, root, ask)
    assert refused["not_allowed"]
    allow(root)
    found = python_assist.request(root, root, ask)
    assert found["columns"] == [{"name": "name", "type": "string"}]
    assert found["row_count"] == 2
    assert (root / "code" / "step.py").read_text() == SAME


def complete(root, text, inputs=()):
    lines = text.split("\n")
    return python_assist.complete(root, text, len(lines), len(lines[-1]), inputs)


def test_completion(root):
    found = complete(root, "def run(refunds):\n    refunds.filt")
    assert found["prefix"] == 4
    assert found["items"][0]["name"] == "filter"
    assert found["items"][0]["signature"].startswith("filter(")
    inputs = [
        {"name": "orders", "columns": [{"name": "id", "type": "long"}]},
        {"name": "refunds", "columns": [{"name": "메모", "type": "string"}]},
    ]
    found = complete(root, 'def run(orders, refunds):\n    refunds["', inputs)
    assert [(i["name"], i["table"]) for i in found["items"]] == [
        ("메모", "refunds"),
        ("id", "orders"),
    ]
    names = [i["name"] for i in complete(root, "import json\njson.du")["items"]]
    assert "dumps" in names
    pytest.importorskip("pandas")
    text = "import pandas as pd\ndef run(df: pd.DataFrame):\n    df.drop_dup"
    assert complete(root, text)["items"][0]["name"] == "drop_duplicates"


def test_the_command(root):
    write(root, SAME)
    job(root)

    def command(*args):
        return subprocess.run(
            ["icebrewer", "--root", str(root), "python", *args, "--json"],
            capture_output=True,
            text=True,
            check=True,
            env=dict(
                os.environ,
                PATH=os.path.dirname(os.sys.executable) + os.pathsep + os.environ["PATH"],
            ),
        )

    assert json.loads(command().stdout)["enabled"] is False
    state = json.loads(command("on").stdout)
    assert state["enabled"] and state["files"][0]["approved"]
    assert json.loads(command("off").stdout)["enabled"] is False


@contextmanager
def serving(project, path):
    """The editor's server, asked as its page asks it, without a browser."""
    held, ready = [], threading.Event()

    def forever(http):
        held.append(http)
        ready.set()
        real(http)

    real = server.ThreadingHTTPServer.serve_forever
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.ThreadingHTTPServer, "serve_forever", forever)
        thread = threading.Thread(
            target=server.serve, args=(path, 0, project), daemon=True
        )
        thread.start()
        assert ready.wait(30)
        host = f"127.0.0.1:{held[0].server_address[1]}"

        def post(route, body):
            client = HTTPConnection(host, timeout=60)
            try:
                client.request(
                    "POST",
                    route,
                    json.dumps(body),
                    {"Origin": "http://" + host, "Content-Type": "application/json"},
                )
                response = client.getresponse()
                assert response.status == 200
                return json.loads(response.read())
            finally:
                client.close()

        try:
            yield post
        finally:
            held[0].shutdown()
            thread.join(30)


def test_the_server_opens_a_job_and_answers_about_python(root):
    write(root, SAME)
    definition = job(root)
    with serving(root, definition) as post:
        opened = post("/open", {})
        assert "error" not in opened, opened
        assert opened["source"] == definition.read_text()
        found = post("/python", {"op": "state"})
        assert [f["path"] for f in found["files"]] == ["code/step.py"]
        read = post("/python", {"op": "read", "code": "code/step.py"})
        assert read["text"] == SAME


def start_one(root, session, then):
    """Code which starts a process that waits, writes its number and goes on."""
    return (
        "import os, subprocess, time\n"
        "def run(orders):\n"
        f"    child = subprocess.Popen(['sleep', '60'], start_new_session={session})\n"
        f"    with open({str(root / 'pid')!r}, 'w') as out:\n"
        "        out.write(str(child.pid))\n"
        f"    {then}\n"
    )


def ends(root):
    pid = int((root / "pid").read_text())
    for _ in range(100):
        if gone(pid):
            return True
        time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)  # leave nothing behind, then fail
    return False


@pytest.mark.parametrize("session", [False, True])
def test_the_time_limit_ends_what_the_code_started(root, session, monkeypatch):
    # The limit counts from the start of the process, which takes long on a busy
    # computer. Let it run out once the code has started its process.
    def clock():
        started = (root / "pid").exists() and (root / "pid").read_text()
        return time.monotonic() + (1000 if started else 0)

    fake = SimpleNamespace(monotonic=clock, sleep=time.sleep)
    monkeypatch.setattr(python_step, "time", fake)
    error = failure(root, start_one(root, session, "time.sleep(60)"), time_limit=600)
    assert "ran longer than 600 seconds" in str(error)
    assert ends(root)


@pytest.mark.parametrize("session", [False, True])
def test_a_stop_ends_what_the_code_started(root, session):
    def stop():
        if (root / "pid").exists() and (root / "pid").read_text():
            raise memory.Stopped  # at once, before the next look

    with pytest.raises(memory.Stopped), memory.until(stop):
        call(root, start_one(root, session, "time.sleep(60)"))
    assert ends(root)


def test_a_process_which_ends_itself_leaves_nothing_of_its_group(root):
    failure(root, start_one(root, False, "os._exit(1)"))
    assert ends(root)


@pytest.mark.parametrize("session", [False, True])
def test_killing_icebrewer_ends_what_the_code_started(root, session):
    write(root, start_one(root, session, "time.sleep(60)"))
    allow(root)
    runner = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys, pyarrow as pa\n"
            "from icebrewer import python_step\n"
            "step = dict(type='python', code='code/step.py')\n"
            "python_step.run(step, [('orders', pa.table({'x': [1]}))],"
            " base=sys.argv[1], project=sys.argv[1])\n",
            str(root),
        ]
    )
    try:
        for _ in range(1200):
            if (root / "pid").exists() and (root / "pid").read_text():
                break
            assert runner.poll() is None
            time.sleep(0.05)
    finally:
        runner.kill()
        runner.wait()
    assert ends(root)


def test_a_step_put_before_python_is_what_it_is_given(root):
    # Python takes its inputs by their order, so no name in the code changes.
    write(root, SAME)
    allow(root)
    definition = job(root)
    definition.write_text(
        definition.read_text()
        .replace("from: orders}", "from: kept}")
        .replace("transform:\n", "transform:\n  kept: {from: orders, filter: qty > 3}\n")
    )
    report = preview.run(root, definition, 10)
    assert report["ok"], report["errors"]
    jobs.run(root, definition)
    loaded = storage.catalog(root).load_table("shop.out").scan().to_arrow()
    assert loaded.column("id").to_pylist() == [2]
