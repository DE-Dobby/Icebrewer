"""The examples of examples/collect, run by ``icebrewer run`` as a real process
against the fake services, also killed at random moments. After every run which
ends, the tables hold what reading everything again would give."""

import importlib.util
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

import pytest

from icebrewer import jobs, storage

EXAMPLES = Path(__file__).parent.parent / "examples" / "collect"
spec = importlib.util.spec_from_file_location(
    "fake_services", EXAMPLES / "fake_services.py"
)
fake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fake)


@pytest.fixture
def services():
    server = fake.serve()
    yield server
    server.shutdown()


@pytest.fixture
def project(tmp_path, monkeypatch, services):
    root = tmp_path / "project"
    shutil.copytree(EXAMPLES, root)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("ICEBREWER_PYTHON", "trust")
    for name, value in fake.connections(services.server_address[1]).items():
        monkeypatch.setenv(name, value)
    return root


def command(root, *args):
    return [
        sys.executable,
        "-c",
        "from icebrewer.entry import main; main()",
        *args,
        "--root",
        str(root),
    ]


def icebrewer(root, *args, ok=True):
    done = subprocess.run(
        command(root, *args, "--json"),
        cwd=root,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert fake.KEY not in done.stdout + done.stderr
    assert (done.returncode == 0) is ok, done.stdout + done.stderr
    return json.loads(done.stdout)


def killed(root, job, after, *args):
    """Start a run and kill it, with everything it started, after ``after``
    seconds. Whether it had ended by itself."""
    process = subprocess.Popen(
        command(root, "run", job, *args),
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        process.wait(after)
        return True
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        return False


def rolled_back(root, table):
    """Take the newest load of a table back, as a person would."""
    history = storage.catalog(root).load_table(table).history()
    done = command(root, "rollback", table, str(history[-2].snapshot_id))
    subprocess.run(done, cwd=root, check=True, capture_output=True, timeout=240)


def rows(root, name):
    cat = storage.catalog(root)
    if not cat.table_exists(name):
        return []
    return cat.load_table(name).scan().to_arrow().to_pylist()


def keyed(found, *keys):
    return sorted(found, key=lambda row: tuple(row[k] for k in keys))


def btc_truth(chain):
    blocks, txs = [], []
    for height in range(len(chain.hashes)):
        block = fake.btc_block(chain, height)
        blocks.append(
            dict(
                height=height,
                hash=block["hash"],
                time=block["time"],
                txs=len(block["tx"]),
            )
        )
        txs += [
            dict(
                height=height,
                txid=tx["txid"],
                value=Decimal(repr(tx["value"])).quantize(Decimal("1.00000000")),
            )
            for tx in block["tx"]
        ]
    return blocks, txs


def btc_tables(root):
    return (
        keyed(rows(root, "btc.blocks"), "height"),
        keyed(rows(root, "btc.txs"), "height", "txid"),
    )


def btc_equals_a_reload(root, state):
    blocks, txs = btc_truth(state.btc)
    found = btc_tables(root)
    assert found[0] == blocks
    assert found[1] == keyed(txs, "height", "txid")


def btc_whole(root):
    """Whatever was reached: blocks without a gap, each with its transactions."""
    blocks, txs = btc_tables(root)
    assert [b["height"] for b in blocks] == list(range(len(blocks)))
    counts = {}
    for tx in txs:
        counts[tx["height"]] = counts.get(tx["height"], 0) + 1
    assert counts == {b["height"]: b["txs"] for b in blocks}


def test_bitcoin_rounds_reorganisations_and_a_node_behind(project, services):
    state = services.state
    first = icebrewer(project, "run", "bitcoin.yaml", "--run-id", "one")
    assert first["rounds"] == 3 and not first["more"] and not first["nothing_new"]
    btc_equals_a_reload(project, state)

    quiet = icebrewer(project, "run", "bitcoin.yaml")
    assert quiet["nothing_new"] and quiet["rounds"] == 1

    state.btc.mine(2)
    found = icebrewer(project, "run", "bitcoin.yaml")
    loaded = [s for s in found["steps"].values() if s.get("table") == "btc.blocks"]
    assert loaded[0]["added"] == 2 and loaded[0]["deleted"] == 0
    btc_equals_a_reload(project, state)

    state.btc.reorganise(3, 5)
    found = icebrewer(project, "run", "bitcoin.yaml")
    replaced = [
        s["replaced"] for s in found["steps"].values() if s.get("table") == "btc.blocks"
    ]
    assert int(replaced[0]["removed"]) == 3 and int(replaced[0]["added"]) == 5
    btc_equals_a_reload(project, state)

    state.btc.reorganise(2, 2)  # as long as before
    icebrewer(project, "run", "bitcoin.yaml")
    btc_equals_a_reload(project, state)

    before = btc_tables(project)
    state.lag = 4
    assert icebrewer(project, "run", "bitcoin.yaml")["nothing_new"]
    assert btc_tables(project) == before
    state.lag = 0

    # A shorter chain is seen once it grows past what was read.
    state.btc.reorganise(4, 1)
    icebrewer(project, "run", "bitcoin.yaml")
    state.btc.mine(5)
    icebrewer(project, "run", "bitcoin.yaml")
    btc_equals_a_reload(project, state)

    shown = icebrewer(project, "position", "bitcoin.yaml")["steps"][0]
    assert shown["agree"]
    assert [t["table"] for t in shown["tables"]] == ["btc.blocks", "btc.txs"]
    tip = len(state.btc.hashes) - 1
    assert shown["tables"][0]["label"] == f"block {tip:,}"
    assert shown["tables"][0]["position"]["hashes"][-1] == [tip, state.btc.hashes[-1]]

    # --from-start reads all again and leaves the same rows, not more.
    icebrewer(project, "run", "bitcoin.yaml", "--from-start")
    btc_equals_a_reload(project, state)
    # An ID which is done calls nothing.
    calls = state.calls
    icebrewer(project, "run", "bitcoin.yaml", "--run-id", "one")
    assert state.calls == calls


def test_bitcoin_survives_kill_at_random_moments(project, services):
    state = services.state
    state.slow = 0.01  # so that a kill also meets the fetching
    seed = int(os.environ.get("COLLECT_SEED", "7"))
    chosen = random.Random(seed)
    kills = 0
    for turn in range(10):
        # The same ID until it ends, as a scheduler runs a slot again.
        run_id = f"slot-{turn}"
        if turn % 3 == 2:
            state.btc.reorganise(chosen.randint(1, 4), chosen.randint(4, 30))
        else:
            state.btc.mine(chosen.randint(1, 30))
        for _ in range(3):
            if killed(project, "bitcoin.yaml", chosen.uniform(0.7, 4), "--run-id", run_id):
                break
            kills += 1
            btc_whole(project)
        icebrewer(project, "run", "bitcoin.yaml", "--run-id", run_id)
        btc_equals_a_reload(project, state)
    assert kills >= 5, kills


def test_errors_of_the_node_may_pass(project, services):
    state = services.state
    job = project / "bitcoin.yaml"
    retrying = job.read_text()
    job.write_text(retrying.replace("retry: {times: 3, wait: 30s}\n", ""))
    for status in (429, 500, 503):
        state.fail = [status]
        said = icebrewer(project, "run", "bitcoin.yaml", ok=False)
        assert str(status) in said["error"]
        assert rows(project, "btc.blocks") == []
    state.fail = [503]
    # The next attempt of the same run goes through.
    job.write_text(retrying.replace("wait: 30s", "wait: 10s"))
    icebrewer(project, "run", "bitcoin.yaml")
    btc_equals_a_reload(project, state)


def eth_truth(chain):
    blocks, txs = [], []
    for number in range(len(chain.hashes)):
        block = fake.eth_block(chain, number)
        blocks.append(
            dict(
                number=number,
                hash=block["hash"],
                time=int(block["timestamp"], 16),
                txs=len(block["transactions"]),
            )
        )
        txs += [
            dict(
                number=number,
                hash=tx["hash"],
                sender=tx["from"],
                receiver=tx["to"],
                wei=str(int(tx["value"], 16)),
            )
            for tx in block["transactions"]
        ]
    return blocks, txs


def test_ethereum_with_amounts_as_text(project, services):
    state = services.state

    def same():
        blocks, txs = eth_truth(state.eth)
        assert keyed(rows(project, "eth.blocks"), "number") == blocks
        assert keyed(rows(project, "eth.txs"), "number", "hash") == keyed(
            txs, "number", "hash"
        )
        return txs

    icebrewer(project, "run", "ethereum.yaml")
    assert max(len(tx["wei"]) for tx in same()) > 70
    # One block at a time, also such as hold no transaction.
    for _ in range(4):
        state.eth.mine()
        icebrewer(project, "run", "ethereum.yaml")
        same()
    state.eth.reorganise(3, 4)
    icebrewer(project, "run", "ethereum.yaml")
    same()


def test_pages_with_updated_since_and_a_feed(project, services):
    state = services.state

    def orders():
        found = keyed(rows(project, "shop.orders"), "id")
        assert found == [state.orders[i] for i in sorted(state.orders)]

    icebrewer(project, "run", "orders.yaml")
    orders()
    for _ in range(3):
        state.sell(9, again=3)
        icebrewer(project, "run", "orders.yaml")
        orders()
    state.fail = [500]
    icebrewer(project, "run", "orders.yaml", ok=False)
    state.sell(2, again=1)
    icebrewer(project, "run", "orders.yaml")
    orders()

    seen = {}

    def feed():
        newest = sorted(state.orders.values(), key=lambda o: o["updated_at"])[-10:]
        seen.update({o["id"]: dict(o) for o in newest})
        assert keyed(rows(project, "news.items"), "id") == [seen[i] for i in sorted(seen)]

    icebrewer(project, "run", "feed.yaml")
    feed()
    icebrewer(project, "run", "feed.yaml")
    feed()
    state.sell(4, again=2)
    icebrewer(project, "run", "feed.yaml")
    feed()


def test_verify_asks_the_service_once_and_writes_nothing(project, services):
    state = services.state

    def previewed(job):
        said = icebrewer(project, "verify", job)
        assert said["ok"], said["errors"]
        return said["steps"]

    for job in ("bitcoin.yaml", "orders.yaml", "feed.yaml"):
        previewed(job)
    assert not (project / ".icebrewer" / "catalog.db").exists()

    icebrewer(project, "run", "bitcoin.yaml")
    icebrewer(project, "run", "orders.yaml")
    tables = btc_tables(project), rows(project, "shop.orders")
    where = icebrewer(project, "position", "bitcoin.yaml")

    state.btc.reorganise(3, 5)
    steps = previewed("bitcoin.yaml")
    loaded = {s["table"]: s for s in steps.values() if "table" in s}
    blocks = loaded["btc.blocks"]
    assert blocks["replaced"] == 3 and blocks["incoming"] == 5
    assert blocks["after"] == len(state.btc.hashes)
    assert blocks["comparison"]["scope"] == "replace_from"
    previewed("orders.yaml")
    assert (btc_tables(project), rows(project, "shop.orders")) == tables
    assert icebrewer(project, "position", "bitcoin.yaml") == where

    # The run does what the preview said.
    found = icebrewer(project, "run", "bitcoin.yaml")
    replaced = [
        s["replaced"] for s in found["steps"].values() if s.get("table") == "btc.blocks"
    ]
    assert int(replaced[0]["removed"]) == 3 and int(replaced[0]["added"]) == 5

    done = subprocess.run(
        command(project, "verify", "bitcoin.yaml", "--lang", "ko"),
        cwd=project,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "0행을 읽었어요" in done.stdout and fake.KEY not in done.stdout


def test_a_preview_stops_at_its_limit(project):
    code = project / "code" / "feed.py"
    code.write_text(
        "import pyarrow as pa\n\n\n"
        "def collect(*, news):\n"
        "    for n in range(100):\n"
        "        yield pa.table({'id': [str(n * 300 + i) for i in range(300)]})\n"
    )
    said = icebrewer(project, "verify", "feed.yaml")
    step = next(s for s in said["steps"].values() if "collect" in s)
    assert step["collect"]["stopped"] and step["rows"] == 1200


def test_history_tells_rounds_and_repeated_keys(project, services):
    first = icebrewer(project, "run", "bitcoin.yaml")
    assert first["rounds"] == 3
    run = icebrewer(project, "logs", "bitcoin", first["run_id"])
    steps = run["steps"]
    rounds = steps["chain.blocks"]["rounds"]
    assert rounds == steps["chain.txs"]["rounds"]
    assert [r["round"] for r in rounds] == [1, 2, 3]
    assert [r["more"] for r in rounds] == [True, True, False]
    assert {r["state"] for r in rounds} == {"saved"}
    assert all(r["started"] <= r["finished"] for r in rounds)
    assert all(r["label"].startswith("block ") for r in rounds)
    assert sum(r["tables"]["btc.blocks"]["added"] for r in rounds) == len(
        services.state.btc.hashes
    )
    assert steps["chain.blocks"]["more"] is False

    services.state.btc.reorganise(3, 5)
    found = icebrewer(project, "run", "bitcoin.yaml")
    run = icebrewer(project, "logs", "bitcoin", found["run_id"])
    blocks = next(
        s for s in run["steps"].values() if s.get("table") == "btc.blocks" and "replaced" in s
    )
    assert int(blocks["replaced"]["removed"]) == 3
    assert blocks["replaced"]["highest_before"] and blocks["replaced"]["value"]


def test_history_keeps_a_few_repeated_keys_and_the_failed_round(project):
    (project / "code" / "feed.py").write_text(
        "import pyarrow as pa\n\n\n"
        "def collect(*, news):\n"
        "    yield pa.table({'id': ['a', 'a', 'b', 'b', 'c', 'c', 'd', 'd', 'e']})\n"
    )
    text = (project / "feed.yaml").read_text()
    text = text.replace("mode: upsert, key: id", "mode: overwrite, check: {unique: id}")
    (project / "feed.yaml").write_text(text)
    said = icebrewer(project, "run", "feed.yaml", ok=False)
    assert said["error"]
    run = icebrewer(project, "logs", "feed")[0]
    said = icebrewer(project, "logs", "feed", run["run_id"])
    assert not any("repeated" in step for step in said["steps"].values())
    # The editor of this computer shows them.
    steps = jobs.logs(project, "feed", run["run_id"])["steps"]
    assert steps["items"]["rounds"][0]["state"] == "failed"
    repeated = next(s["repeated"] for s in steps.values() if s.get("repeated"))
    assert repeated == {
        "columns": ["id"],
        "keys": [{"values": [key], "rows": 2} for key in "abc"],
    }


def test_a_run_of_several_days_is_refused(project):
    text = "run_date: {days_ago: 1}\n" + (project / "bitcoin.yaml").read_text()
    (project / "bitcoin.yaml").write_text(text)
    said = icebrewer(
        project, "run", "bitcoin.yaml", "--from", "2026-01-01", "--to", "2026-01-02",
        ok=False,
    )
    assert "remembers a position" in said["error"]


def test_a_position_survives_table_care(project, services):
    state = services.state
    for _ in range(3):
        state.btc.mine(3)
        icebrewer(project, "run", "bitcoin.yaml")
    for table in ("btc.blocks", "btc.txs"):
        for _ in range(2):
            icebrewer(
                project, "maintain", table, "--yes", "--keep-days", "0", "--keep", "1"
            )
    state.btc.reorganise(2, 4)
    icebrewer(project, "run", "bitcoin.yaml")
    btc_equals_a_reload(project, state)


def test_a_person_switches_python_on_and_reads_what_was_done(project, monkeypatch):
    monkeypatch.delenv("ICEBREWER_PYTHON")
    said = icebrewer(project, "run", "bitcoin.yaml", ok=False)
    assert "switched off" in said["error"]
    listed = icebrewer(project, "python", "on")["files"]
    found = {item["path"]: item.get("connections") for item in listed}
    assert found["code/bitcoin.py"] == ["bitcoin_node"]
    assert all(item["approved"] for item in listed)
    icebrewer(project, "run", "bitcoin.yaml")
    text = subprocess.run(
        command(project, "position", "bitcoin.yaml"),
        cwd=project,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "btc.blocks\tblock 29\t" in text and fake.KEY not in text
    # Nothing of the key is kept anywhere in the project.
    for path in project.rglob("*"):
        if path.is_file() and not path.name.startswith("fake_services"):
            assert fake.KEY.encode() not in path.read_bytes(), path


def test_what_a_person_has_to_put_right(project, services, monkeypatch):
    state = services.state
    job = project / "bitcoin.yaml"
    job.write_text(job.read_text().replace("retry: {times: 3, wait: 30s}\n", ""))
    state.fail = [503]
    icebrewer(project, "run", "bitcoin.yaml", ok=False)
    icebrewer(project, "run", "bitcoin.yaml", "--resume")
    btc_equals_a_reload(project, state)

    # The same node reached by another name: a person says that it is the same.
    name = "ICEBREWER_CONNECTION_BITCOIN_NODE"
    monkeypatch.setenv(name, os.environ[name].replace("127.0.0.1", "localhost"))
    state.btc.mine(2)
    said = icebrewer(project, "run", "bitcoin.yaml", ok=False)
    assert "another connection or host" in said["error"]
    icebrewer(project, "run", "bitcoin.yaml", "--same-source")
    btc_equals_a_reload(project, state)

    # One table of the two rolled back: the tables no longer hold the same run.
    state.btc.mine(2)
    icebrewer(project, "run", "bitcoin.yaml")
    # Alone, as another tool could: the command takes the group back together.
    cat = storage.catalog(project)
    history = cat.load_table("btc.txs").history()
    storage.rollback(cat, "btc.txs", history[-2].snapshot_id)
    said = icebrewer(project, "run", "bitcoin.yaml", ok=False)
    assert "do not hold the same run" in said["error"]
    rolled_back(project, "btc.blocks")
    icebrewer(project, "run", "bitcoin.yaml")
    btc_equals_a_reload(project, state)

    logged = icebrewer(project, "logs", "bitcoin")
    assert logged


def test_the_page_reads_positions_and_tries_unsaved_code(
    project, services, monkeypatch
):
    from icebrewer import pipeline, python_assist, python_consent

    monkeypatch.setattr(python_consent, "_trusted", {str(project.resolve())})

    doc = pipeline.compile_graph(
        pipeline.parse((project / "bitcoin.yaml").read_text())
    )

    def asked(op, **body):
        said = python_assist.request(
            project, project, dict(op=op, doc=doc, job="bitcoin", **body), "en"
        )
        return json.loads(json.dumps(said, default=str))

    (step,) = asked("positions")["steps"]
    assert step["state"] == "not_run" and step["takes_position"]

    code = (project / "code" / "bitcoin.py").read_text()
    known = asked(
        "inspect", collect=True, text=code, connections=["bitcoin_node"]
    )
    assert known["position"] and known["connections"] == ["bitcoin_node"]
    assert "per_run" in [s["name"] for s in known["settings"]]

    icebrewer(project, "run", "bitcoin.yaml")
    (step,) = asked("positions")["steps"]
    assert step["state"] == "kept" and step["agree"]
    tip = len(services.state.btc.hashes) - 1
    assert step["tables"][0]["rows"] == tip + 1
    assert step["tables"][0]["position"]["hashes"][-1][0] == tip

    run = icebrewer(project, "logs", "bitcoin")[0]
    run = icebrewer(project, "logs", "bitcoin", run["run_id"])
    node = run["steps"]["chain.blocks"]
    assert node["position"]["hashes"][-1][0] == tip and node["collect"] == "chain"

    services.state.btc.reorganise(3, 5)
    before = btc_tables(project)
    said = asked("try", collect=True, step="chain.blocks", text=code)
    assert "tables" in said, said
    blocks = next(t for t in said["tables"] if t["name"] == "blocks")
    assert blocks["row_count"] == 5 and blocks["targets"] == [
        {"table": "btc.blocks", "removes": 3}
    ]
    assert said["replace_from"] == str(tip - 2) and said["position"]["value"]
    assert btc_tables(project) == before

    found = icebrewer(project, "run", "bitcoin.yaml")
    run = icebrewer(project, "logs", "bitcoin", found["run_id"])
    replaced = next(
        s["replaced"]
        for s in run["steps"].values()
        if s.get("table") == "btc.blocks" and "replaced" in s
    )
    assert replaced["lowest"] == "0" and replaced["highest"] == str(tip + 2)
    assert replaced["distinct"] == {"removed": 3, "added": 5, "above": 2}


def test_the_flow_preview_shows_what_a_collect_step_read(project, monkeypatch):
    from icebrewer import flow, pipeline, python_consent

    monkeypatch.setattr(python_consent, "_trusted", {str(project.resolve())})
    steps = pipeline.compile_graph(
        pipeline.parse((project / "bitcoin.yaml").read_text())
    )["steps"]
    body = dict(steps=steps, read="auto", tab="one", seq=1, key="")
    said = json.loads(
        json.dumps(flow.request(project, project, body, {}), default=str)
    )
    found = said["results"]["chain.blocks"]
    assert found["state"] == "ok" and found["rows"] == 10, said
    assert found["collect"]["more"] and found["collect"]["label"] == "block 9"
    assert not (project / ".icebrewer" / "catalog.db").exists()


# Another computer runs the same job while collect() is out: it has its own job
# line, so only the commit can see it.
RACED = {
    "append": (
        "collect:\n  s: {python: code/a.py}\n"
        "serve:\n  race.a: {from: s, mode: append}\n",
        "import pyarrow as pa\nfrom icebrewer import Position\n\n\n"
        "def collect(position=None):\n"
        "    n = position or 0\n"
        "    yield pa.table({'id': [n, n + 1]})\n"
        "    yield Position(n + 2)\n",
    ),
    "replace_from and upsert": (
        "collect:\n  s: {python: code/a.py, tables: [a, b]}\n"
        "serve:\n"
        "  race.a: {from: s.a, mode: replace_from, column: id}\n"
        "  race.b: {from: s.b, mode: upsert, key: id}\n",
        "import pyarrow as pa\nfrom icebrewer import Position, ReplaceFrom\n\n\n"
        "def collect(position=None):\n"
        "    n = position or 0\n"
        "    yield ReplaceFrom(n)\n"
        "    rows = pa.table({'id': [n, n + 1]})\n"
        "    yield {'a': rows, 'b': rows}\n"
        "    yield Position(n + 2)\n",
    ),
}


@pytest.mark.parametrize("before", [0, 1])
@pytest.mark.parametrize("job", RACED)
def test_what_another_computer_saved_during_a_call_is_not_lost(
    project, monkeypatch, job, before
):
    from icebrewer import collect, engine, pipeline, python_consent

    monkeypatch.setattr(python_consent, "_trusted", {str(project.resolve())})
    monkeypatch.chdir(project)
    text, code = RACED[job]
    (project / "code" / "a.py").write_text(code)
    doc = pipeline.compile_graph(pipeline.parse(text))
    names = [s["table"] for s in doc["steps"].values() if s["type"] == "load"]

    def run():
        engine.execute(
            pipeline.compile_graph(pipeline.parse(text)),
            project,
            catalog_root=project,
        )

    def held():
        return [sorted(row["id"] for row in rows(project, n)) for n in names]

    for _ in range(before):
        run()
    real, others = collect.call, []

    def overtaken(*args, **kwargs):
        found = real(*args, **kwargs)
        if not others:
            others.append(None)
            run()  # what was read is the same, and it is saved first
            run()
        return found

    monkeypatch.setattr(collect, "call", overtaken)
    with pytest.raises(ValueError, match="Publication conflict"):
        run()
    stored = list(range(2 * (before + 2)))
    assert held() == [stored] * len(names)
    run()
    assert held() == [[*stored, stored[-1] + 1, stored[-1] + 2]] * len(names)


def feed(project, body):
    (project / "code" / "a.py").write_text(
        "from icebrewer import Position\n\n\n"
        "def collect(position=None, *, news):\n" + body
    )
    (project / "a.yaml").write_text(
        "collect:\n  s: {python: code/a.py, connections: [news]}\n"
        "serve:\n  race.a: {from: s, mode: append}\n"
    )


@pytest.mark.parametrize(
    "body",
    [
        "    yield {'id': [1]}\n    yield Position(None)\n",
        "    yield {'id': [1]}\n    yield Position(1)\n    yield Position(None)\n",
    ],
)
def test_a_position_of_none_is_refused_and_nothing_saved(project, body):
    body = body.replace("{'id': [1]}", "pa.table({'id': [1]})")
    feed(project, "    import pyarrow as pa\n" + body)
    said = icebrewer(project, "run", "a.yaml", ok=False)
    assert "Position(None)" in said["error"]
    assert rows(project, "race.a") == []


def test_an_exception_named_after_a_secret_is_not_told(project):
    feed(
        project,
        "    class E(Exception):\n        pass\n\n"
        "    E.__name__ = 'Err_' + news.rsplit('/', 1)[-1]\n"
        "    raise E('boom')\n    yield\n",
    )
    secret = os.environ["ICEBREWER_CONNECTION_NEWS"].rsplit("/", 1)[-1]
    done = subprocess.run(
        command(project, "run", "a.yaml", "--json"),
        cwd=project,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert done.returncode and "Err_" in done.stdout
    assert secret not in done.stdout + done.stderr, done.stdout
    said = icebrewer(project, "logs", "a")
    assert secret not in json.dumps(said)


@pytest.mark.parametrize("ending", ["a failed check", "a stop"])
def test_a_round_which_saved_nothing_is_in_no_total(project, monkeypatch, ending):
    from icebrewer import engine, pipeline, python_consent

    monkeypatch.setattr(python_consent, "_trusted", {str(project.resolve())})
    monkeypatch.chdir(project)
    # The third round gives a key twice.
    (project / "code" / "a.py").write_text(
        "import pyarrow as pa\nfrom icebrewer import Position, ReplaceFrom\n\n\n"
        "def collect(position=None):\n"
        "    n = position or 0\n"
        "    yield ReplaceFrom(n)\n"
        "    yield pa.table({'id': [n, n + 1], 'k': [n, n + 1 if n < 4 else n]})\n"
        "    yield Position(n + 2, more=n < 4)\n"
    )
    check = "" if ending == "a stop" else ", check: {unique: k}"
    doc = pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  s: {python: code/a.py}\nserve:\n  race.a: "
            "{from: s, mode: replace_from, column: id" + check + "}\n"
        )
    )
    results = {}
    if ending == "a stop":
        from icebrewer import collect, jobs, memory

        real, calls = collect.call, []

        def counted(*args, **kwargs):
            calls.append(None)
            return real(*args, **kwargs)

        def stopped():
            # Once the third round was read, before it is saved.
            if len(calls) == 3:
                raise memory.Stopped

        monkeypatch.setattr(collect, "call", counted)
        monkeypatch.setattr(jobs, "check_stop", stopped)
    with pytest.raises(BaseException):
        engine.execute(doc, project, catalog_root=project, results=results)
    assert [r["id"] for r in rows(project, "race.a")] != []
    assert len(rows(project, "race.a")) == 4
    load = next(v for v in results.values() if v.get("table") == "race.a")
    assert load["rows"] == load["added"] == load["committed"] == 4
    assert load["account"]["output"] == 4
    assert load["replaced"]["added"] == 4 and load["replaced"]["table_rows"] == 4


@pytest.mark.parametrize("tables", ["", ", tables: [a, b]"])
def test_a_refusal_names_the_step_once(project, tables):
    (project / "code" / "a.py").write_text(
        "def collect(position=None):\n    return []\n"
    )
    load = "s.a" if tables else "s"
    (project / "a.yaml").write_text(
        "collect:\n  s: {python: code/a.py" + tables + "}\n"
        "serve:\n  race.a: {from: " + load + ", mode: append}\n"
        + ("  race.b: {from: s.b, mode: append}\n" if tables else "")
    )
    for language, starts in (("en", "s: collect() yields"), ("ko", "s: collect()는")):
        for more in ((), ("--json",)):
            done = subprocess.run(
                command(project, "run", "a.yaml", "--lang", language, *more),
                cwd=project,
                capture_output=True,
                text=True,
                timeout=240,
            )
            said = done.stdout + done.stderr
            # --json keeps the error as it was raised, in English.
            assert done.returncode, said
            assert ("s: collect() yields" if more else starts) in said, said
            assert "s: s: " not in said, said


# A catch-up of three rounds which waits for Stop at the moment in argv[2].
STOPPABLE = """
import sys, time
from pathlib import Path
from icebrewer import cli, collect, engine, memory, turns
turns.spare = lambda: 64 << 30
moment, calls, writes = sys.argv[2], [], []
read, others, publish = collect.call, engine._others_wait, memory.publish_many

def hold():
    Path("going").touch()
    while True:
        time.sleep(0.05)

def counted(*args, **kwargs):
    calls.append(None)
    if moment == "first" or moment == "third" and len(calls) == 3:
        hold()
    return read(*args, **kwargs)

def between():
    if moment == "between" and len(calls) == 2:
        Path("going").touch()
        while not Path("pressed").exists():
            time.sleep(0.05)
    return others()

def saved(tables, commit):
    publish(tables, commit)
    writes.append(tables)
    # The second round is committed, and still in its write.
    if moment == "saving" and len(writes) == 2:
        Path("going").touch()
        while not Path("pressed").exists():
            time.sleep(0.05)
        time.sleep(1)

collect.call, engine._others_wait, memory.publish_many = counted, between, saved
sys.argv = ["icebrewer", "--root", sys.argv[1], "run", "feed"]
cli.main()
"""


@pytest.mark.skipif(os.name != "posix", reason="stops by a signal")
@pytest.mark.parametrize(
    "moment, kept, label, stop",
    [
        ("first", {}, None, "stop"),
        ("third", {"race.a": 4, "race.b": 4}, "4", "stop"),
        ("third", {"race.a": 4, "race.b": 4}, "4", "kill"),
        ("between", {"race.a": 4, "race.b": 4}, "4", "stop"),
        # The write under way is finished: the two are saved together.
        ("saving", {"race.a": 4, "race.b": 4}, "4", "stop"),
    ],
)
def test_a_stopped_catch_up_is_stopped_and_keeps_its_rounds(
    project, tmp_path, monkeypatch, moment, kept, label, stop
):
    from icebrewer import jobs, python_consent, turns

    line = tmp_path / "line"
    line.mkdir(mode=0o700)
    monkeypatch.setenv("ICEBREWER_SHARED", str(line))
    monkeypatch.setattr(python_consent, "_trusted", {str(project.resolve())})
    (project / "code" / "a.py").write_text(
        "import pyarrow as pa\nfrom icebrewer import Position, ReplaceFrom\n\n\n"
        "def collect(position=None):\n"
        "    n = position or 0\n"
        "    yield ReplaceFrom(n)\n"
        "    yield pa.table({'id': [n, n + 1]})\n"
        "    yield Position(n + 2, label=str(n + 2), more=n < 4)\n"
    )
    (project / "feed.yaml").write_text(
        "collect:\n  s: {python: code/a.py}\nserve:\n"
        "  race.a: {from: s, mode: replace_from, column: id, check: {unique: id}}\n"
        "  race.b: {from: s, mode: replace_from, column: id}\n"
    )
    jobs.apply(project, project / "feed.yaml")
    child = subprocess.Popen(
        [sys.executable, "-c", STOPPABLE, str(project), moment], cwd=project
    )
    try:
        for _ in range(1200):
            if (project / "going").exists():
                break
            time.sleep(0.05)
        (running,) = turns.look()["running"]
        if stop == "kill":
            child.kill()
        else:
            assert turns.act("stop", running["id"])
        (project / "pressed").touch()
        assert child.wait(40) == (-signal.SIGKILL if stop == "kill" else 128 + signal.SIGTERM)
    finally:
        child.kill()
        child.wait()
    (run,) = jobs.logs(project, "feed")
    run = jobs.logs(project, "feed", run["run_id"])
    assert bool(run.get("stopped")) is (stop == "stop"), run
    if stop == "kill":
        # Nobody pressed Stop: it is said as ended early, with what was kept.
        assert run["status"] in ("partial", "interrupted"), run
        assert run["tables_loaded"] == 2, run
        assert {t: len(rows(project, t)) for t in kept} == kept
        return
    assert {t: len(rows(project, t)) for t in ("race.a", "race.b") if rows(project, t)} == kept
    assert not [s for s in run["steps"].values() if s["status"] == "failed" and not s.get("stopped")]
    done = [r for s in run["steps"].values() for r in s.get("rounds", ()) if r["state"] == "saved"]
    if label:
        assert {r["round"] for r in done} == {1, 2}
        assert done[-1]["label"] == label
        for key, step in run["steps"].items():
            if step.get("table"):
                assert step["committed"] == 4, step
            # No step counts the round which saved nothing.
            assert step.get("account", {}).get("output", step.get("rows")) == 4, (key, step)
            if key != "s":  # What ran in the saved rounds stays done.
                assert step["status"] == "done", (key, step)


def test_every_step_counts_the_rows_of_all_rounds(project, monkeypatch):
    from icebrewer import engine, pipeline, python_consent

    monkeypatch.setattr(python_consent, "_trusted", {str(project.resolve())})
    monkeypatch.chdir(project)
    (project / "code" / "a.py").write_text(
        "import pyarrow as pa\nfrom icebrewer import Position, ReplaceFrom\n\n\n"
        "def collect(position=None):\n"
        "    n = position or 0\n"
        "    yield ReplaceFrom(n)\n"
        "    yield pa.table({'id': [n, n + 1]})\n"
        "    yield Position(n + 2, more=n < 4)\n"
    )
    doc = pipeline.compile_graph(
        pipeline.parse(
            "collect:\n  s: {python: code/a.py}\ntransform:\n"
            "  t: {from: s, filter: id >= 0}\nserve:\n"
            "  race.a: {from: t, mode: replace_from, column: id, check: {unique: id}}\n"
        )
    )
    results = {}
    engine.execute(doc, project, catalog_root=project, results=results)
    assert len(rows(project, "race.a")) == 6
    counted = {
        k: v.get("account", {}).get("output", v.get("rows")) for k, v in results.items()
    }
    assert len(counted) > 2 and set(counted.values()) == {6}, counted


def accounted(root, found, table, before):
    """The account of a load, which adds up against the table before the run."""
    load = next(s for s in found["steps"].values() if s.get("table") == table)
    said = load["replaced"]
    after = len(rows(root, table))
    assert said["table_rows"] == after == before - said["removed"] + said["added"]
    assert (load["deleted"], load["added"]) == (said["removed"], said["added"])
    assert load["rows"] == said["added"]
    return said


def test_rounds_count_against_the_table_before_the_run(project, services, monkeypatch):
    state = services.state
    icebrewer(project, "run", "bitcoin.yaml")
    txs = len(rows(project, "btc.txs"))

    # Read again from the first block, with one block more: four rounds.
    state.btc.mine(1)
    found = icebrewer(project, "run", "bitcoin.yaml", "--from-start")
    assert found["rounds"] == 4
    said = accounted(project, found, "btc.blocks", 30)
    assert (said["removed"], said["added"], said["above"]) == (30, 31, 1)
    assert said["distinct"] == {"removed": 30, "added": 31, "above": 1}
    assert (said["value"], said["highest_before"]) == ("0", "29")
    said = accounted(project, found, "btc.txs", txs)
    assert said["removed"] == txs and said["distinct"]["above"] == 1

    # A catch-up with the chain replaced between its first and second round.
    state.btc.mine(14)
    real, asked = fake.rpc, []

    def rpc(state, path, method, params):
        if method == "getblockcount":
            asked.append(method)
            if len(asked) == 2:
                state.btc.reorganise(17, 20)
        return real(state, path, method, params)

    monkeypatch.setattr(fake, "rpc", rpc)
    txs = len(rows(project, "btc.txs"))
    found = icebrewer(project, "run", "bitcoin.yaml")
    assert found["rounds"] > 2
    btc_equals_a_reload(project, state)
    tip = len(state.btc.hashes)
    said = accounted(project, found, "btc.blocks", 31)
    start = int(said["value"])
    assert start < 31  # a later round reached below what was there
    assert (said["removed"], said["added"]) == (31 - start, tip - start)
    assert said["above"] == tip - 31 and said["highest_before"] == "30"
    assert said["distinct"] == {
        "removed": 31 - start,
        "added": tip - start,
        "above": tip - 31,
    }
    accounted(project, found, "btc.txs", txs)


def test_the_line_of_a_reading_from_the_start(project, services):
    icebrewer(project, "run", "bitcoin.yaml")
    services.state.btc.mine(1)
    done = subprocess.run(
        command(project, "run", "bitcoin.yaml", "--from-start"),
        cwd=project,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert "30 replaced, 1 new" in done.stdout, done.stdout + done.stderr


def printed(root, *args):
    done = subprocess.run(
        command(root, *args), cwd=root, capture_output=True, text=True, timeout=240
    )
    assert done.returncode == 1, done.stdout + done.stderr
    return done.stdout + done.stderr


def test_verify_says_a_missing_connection_once(project, monkeypatch):
    monkeypatch.delenv("ICEBREWER_CONNECTION_BITCOIN_NODE")
    lines = printed(project, "verify", "bitcoin.yaml").splitlines()
    assert sum("is not set" in line for line in lines) == 1
    assert sum(line.endswith("Input chain.blocks failed") for line in lines) == 1
    assert sum(line.endswith("Input chain.txs failed") for line in lines) == 1


def test_a_refused_reading_from_the_start_offers_no_resume(project):
    path = project / "feed.yaml"
    path.write_text(path.read_text().replace("mode: upsert, key: id", "mode: append"))
    (project / "code" / "feed.py").write_text(
        "import pyarrow as pa\nfrom icebrewer import Position\n\n\n"
        "def collect(position=None, *, news):\n"
        "    if position is None:\n"
        "        yield pa.table({'id': [1]})\n"
        "        yield Position(1)\n"
    )
    icebrewer(project, "run", "feed.yaml")
    said = printed(project, "run", "feed.yaml", "--from-start")
    assert "would add every row again" in said
    assert "--resume" not in said
    run = icebrewer(project, "logs", "feed")[0]
    assert icebrewer(project, "logs", "feed", run["run_id"])["resume"] == {
        "available": False,
        "reason": None,
    }


def test_each_way_out_of_a_changed_source_works(project, services, monkeypatch):
    state = services.state
    name = "ICEBREWER_CONNECTION_BITCOIN_NODE"
    other = os.environ[name].replace("127.0.0.1", "localhost")
    icebrewer(project, "run", "bitcoin.yaml")
    monkeypatch.setenv(name, other)
    said = icebrewer(project, "run", "bitcoin.yaml", ok=False)["error"]
    assert "--same-source" in said and "--new-tables from-start" in said
    # From the start, as the message offers it.
    state.btc.mine(1)
    icebrewer(project, "run", "bitcoin.yaml", "--from-start")
    btc_equals_a_reload(project, state)
    # The position of the new place is now the one which holds.
    icebrewer(project, "run", "bitcoin.yaml")


def test_a_changed_source_with_append_offers_only_what_works(
    project, services, monkeypatch
):
    path = project / "feed.yaml"
    text = path.read_text().replace("mode: upsert, key: id", "mode: append")
    path.write_text(text)
    (project / "code" / "feed.py").write_text(
        "import pyarrow as pa\nfrom icebrewer import Position\n\n\n"
        "def collect(position=None, *, news):\n"
        "    yield pa.table({'id': [(position or 0) + 1]})\n"
        "    yield Position((position or 0) + 1)\n"
    )
    icebrewer(project, "run", "feed.yaml")
    name = "ICEBREWER_CONNECTION_NEWS"
    monkeypatch.setenv(name, os.environ[name].replace("127.0.0.1", "localhost"))
    said = icebrewer(project, "run", "feed.yaml", ok=False)["error"]
    assert "--same-source" in said and "--new-tables from-start" in said
    # A new table reads from the start.
    path.write_text(re.sub(r"^  (\w+)\.(\w+):", r"  \1.\2_again:", text, flags=re.M))
    icebrewer(project, "run", "feed.yaml")
    # And the old one reads on where the place is said to be the same.
    path.write_text(text)
    icebrewer(project, "run", "feed.yaml", "--same-source")
