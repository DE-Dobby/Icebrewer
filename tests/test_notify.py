import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from icebrewer import cli, i18n, jobs, notify, pipeline, preview


@pytest.fixture
def hook(monkeypatch):
    calls = []
    codes = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(codes.pop(0) if codes else 200)
            self.send_header("Location", "/redirect")
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv(
            "ICEBREWER_WEBHOOK_TEAM_SLACK",
            f"http://127.0.0.1:{server.server_port}/private-token",
        )
        monkeypatch.setenv("ICEBREWER_LANG", "en")
        worker = threading.Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield calls, codes
        finally:
            server.shutdown()
            worker.join()


def test_retry_and_redirect(hook):
    calls, codes = hook
    codes.extend([503, 204, 302])
    assert notify.test("team_slack") == "Test notification sent."
    assert calls == [{"job": "Icebrewer", "result": "test"}] * 2
    with pytest.raises(ValueError, match="HTTP status 302") as exc:
        notify.test("team_slack")
    assert len(calls) == 3
    assert "private-token" not in str(exc.value)


def test_slack_plain_text(hook, monkeypatch):
    original = notify.payload
    monkeypatch.setattr(
        notify, "payload", lambda _, summary: original("hooks.slack.com", summary)
    )
    notify.test("team_slack")
    assert hook[0][0]["blocks"][0]["text"]["type"] == "plain_text"


def test_bad_target(monkeypatch):
    monkeypatch.setenv("ICEBREWER_LANG", "ko")
    with pytest.raises(ValueError, match="웹훅 이름"):
        notify.test("https://invalid/private-token")
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM_SLACK", "http://[private-token")
    with pytest.raises(ValueError, match="HTTPS 주소가 아니에요") as exc:
        notify.test("team_slack")
    assert "private-token" not in str(exc.value)


@pytest.fixture
def job(tmp_path):
    (tmp_path / "data.csv").write_text("id\nprivate-row\n")

    def create(name="orders", after="", minimum=1, events="failure, warning, success"):
        path = tmp_path / (name + ".yaml")
        path.write_text(f"""name: '<!channel> *alert*'
notify:
  on: [{events}]
  to: team_slack
after: [{after}]
collect:
  source: data.csv
serve:
  sales.{name}:
    from: source
    mode: append
    check:
      min_rows: {minimum}
""")
        return path

    return create


def test_file_and_retry(job, hook, tmp_path):
    path = job()
    preview.run(tmp_path, path, None)
    assert not hook[0]
    for run in ("a", "b", "b"):
        jobs.run(tmp_path, path, run)
    assert [(m["rows_loaded"], m["tables_changed"]) for m in hook[0]] == [
        (1, True),
        (1, True),
        (0, False),
    ]
    assert "private-row" not in str(hook[0])
    assert "private-token" not in str(jobs.logs(tmp_path, "orders", "a"))


def test_failed_chain(job, hook, tmp_path):
    for path in [job(), job("child", "orders", 2), job("later", "child")]:
        jobs.apply(tmp_path, path)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, "orders")
    (msg,) = hook[0]
    assert (msg["root_job"], msg["job"], msg["result"]) == (
        "orders",
        "child",
        "failure",
    )
    assert msg["step"] and msg["reason"]
    assert msg["rows_loaded"] == 1 and msg["tables_changed"]
    assert [r["status"] for r in jobs.logs(tmp_path, "later")] == ["not_run"]
    assert "private-row" not in str(msg)


def test_delivery_failure(job, hook, tmp_path, caplog):
    hook[1].extend([500] * 4)
    jobs.run(tmp_path, job())
    with pytest.raises(ValueError, match="Expected at least"):
        jobs.run(tmp_path, job(minimum=5))
    assert [r["status"] for r in jobs.logs(tmp_path, "orders")] == ["failed", "success"]
    assert caplog.text.count("delivery failed") == 2
    assert "private-token" not in caplog.text


def test_warning(job, hook, tmp_path):
    path = job(events="warning")
    jobs.run(tmp_path, path)
    assert not hook[0]
    (tmp_path / "other.csv").write_text("id,code\nprivate-row,1\nprivate-row,2\n")
    path.write_text(
        path.read_text()
        .replace(
            "serve:",
            "  other: other.csv\ntransform:\n  combined:\n    join: [source, other]\n    by: id\nserve:",
        )
        .replace("from: source", "from: combined")
        .replace("sales.orders", "sales.joined")
    )
    jobs.run(tmp_path, path)
    (msg,) = hook[0]
    assert msg["result"] == "warning" and msg["step"] == "combined"
    assert "private-row" not in str(msg)


def test_roundtrip(job):
    text = job().read_text()
    steps = pipeline.compile_graph(pipeline.parse(text), editor=True)["steps"]
    steps["source"]["path"] = "changed.csv"
    assert (
        pipeline.parse(pipeline.render(text, steps))["notify"]
        == pipeline.parse(text)["notify"]
    )
    for invalid in ("https://invalid/private-token", "bad-name"):
        with pytest.raises(ValueError) as exc:
            pipeline.compile_graph(pipeline.parse(text.replace("team_slack", invalid)))
        assert invalid not in str(exc.value)
    with pytest.raises(ValueError):
        pipeline.compile_graph(pipeline.parse(text.replace("failure", "unknown")))


def test_cli(hook, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["icebrewer", "notify", "test", "team_slack"])
    cli.main()
    assert "sent" in capsys.readouterr().out
    assert hook[0][0]["result"] == "test"


def test_partial_publication(job, hook, tmp_path, monkeypatch):
    path = job()
    path.write_text(path.read_text() + "  sales.second: {from: source, mode: append}\n")
    publish = jobs.engine.storage.publish
    calls = []

    def conflict(*args):
        if calls:
            raise ValueError("Publication conflict: private-row")
        calls.append(True)
        publish(*args)

    monkeypatch.setattr(jobs.engine.storage, "publish", conflict)
    with pytest.raises(ValueError, match="Publication conflict"):
        jobs.run(tmp_path, path)
    (msg,) = hook[0]
    assert msg["rows_loaded"] == 1 and msg["tables_changed"]
    assert msg["result"] == "failure" and "private-row" not in str(msg)


def test_korean_slack(job, hook, tmp_path, monkeypatch):
    original = notify.payload
    monkeypatch.setenv("ICEBREWER_LANG", "ko")
    monkeypatch.setattr(
        notify, "payload", lambda _, summary: original("hooks.slack.com", summary)
    )
    with pytest.raises(ValueError):
        jobs.run(tmp_path, job(minimum=2))
    block = hook[0][0]["blocks"][0]["text"]
    assert block["type"] == "plain_text" and "실패" in block["text"]
    assert "private-row" not in block["text"] and "<!" not in block["text"]


def test_no_new_files_and_dependent_lock(job, hook, tmp_path):
    path = job()
    path.write_text(
        path.read_text().replace(
            "source: data.csv", "source: {path: data.csv, only_new: true}"
        )
    )
    jobs.apply(tmp_path, path)
    jobs.apply(tmp_path, job("child", "orders"))
    jobs.run(tmp_path, "orders", only=True)
    jobs.run(tmp_path, "orders", only=True)
    assert not jobs.logs(tmp_path, "child")
    assert len(hook[0]) == 2
    msg = hook[0][-1]
    assert (msg["rows_loaded"], msg["tables_changed"], msg["result"]) == (
        0,
        False,
        "success",
    )
    with jobs.lock(tmp_path, "child"), pytest.raises(RuntimeError):
        jobs.run(tmp_path, "orders")
    msg = hook[0][-1]
    assert (msg["job"], msg["root_job"], msg["result"]) == (
        "child",
        "orders",
        "failure",
    )
    jobs.run(tmp_path, "orders")
    assert hook[0][-1]["rows_loaded"] == 1
    assert len(hook[0]) == 4


def test_failed_database_notification(job, hook, tmp_path, monkeypatch):
    from icebrewer import database

    path = job()
    path.write_text(
        path.read_text().replace(
            "source: data.csv", "source: {connection: shop, table: orders}"
        )
    )
    secret = "mysql://user:privatepass@127.0.0.1/shop"
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", secret)

    def fail(*args):
        raise RuntimeError(secret)

    monkeypatch.setattr(database, "mysql", fail)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path, "bad")
    (message,) = hook[0]
    assert message["result"] == "failure"
    assert "privatepass" not in str((message, jobs.logs(tmp_path, "orders", "bad")))


def test_cli_languages(hook, monkeypatch, capsys):
    for lang in ("ko", "en"):
        cmd = ["icebrewer", "--lang", lang, "notify", "test", "team_slack"]
        monkeypatch.setattr("sys.argv", cmd)
        cli.main()
        assert ("보냈어요" if lang == "ko" else "sent") in capsys.readouterr().out
        monkeypatch.setattr("sys.argv", cmd + ["--json"])
        cli.main()
        assert json.loads(capsys.readouterr().out) == "Test notification sent."


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_slack_calls_a_failed_min_rows_too_few_rows(lang):
    summary = dict(
        job="orders",
        result="failure",
        step="serve.s.t.check",
        reason="Expected at least 3 rows, found 1",
        rows_loaded=0,
        tables_changed=False,
        run_id="abc",
        duration_seconds=1.0,
    )
    with notify.localized(lang):
        text = str(notify.payload("hooks.slack.com", summary))
    assert i18n.strings(lang)["notifyReasonExpectedAtLeast"] in text


@pytest.mark.parametrize(
    "body,step",
    [
        (
            "collect: {a: a.csv}\nserve:\n"
            "  s.t: {from: a, mode: overwrite, check: {min_rows: 5}}\n",
            "serve.s.t.check",
        ),
        (
            "collect: {a: a.csv}\ntransform:\n"
            "  t: {from: a, group_by: id, metrics: {x: 'sum(nope)'}}\n"
            "serve:\n  s.u: {from: t, mode: overwrite}\n",
            "transform.t",
        ),
        (
            "collect: {a: gone.csv}\nserve:\n  s.w: {from: a, mode: append}\n",
            "collect.a",
        ),
    ],
)
def test_the_failed_step_is_named_without_its_line(hook, tmp_path, body, step):
    (tmp_path / "a.csv").write_text("id,v\n1,5\n")
    path = tmp_path / "j.yaml"
    path.write_text("notify: {on: [failure], to: team_slack}\n" + body)
    with pytest.raises(ValueError):
        jobs.run(tmp_path, path)
    (summary,) = hook[0]
    assert summary["step"] == step
    for lang in ("en", "ko"):
        with notify.localized(lang):
            text = notify.payload("hooks.slack.com", summary)["blocks"][0]["text"]
        assert step in text["text"] and "line" not in text["text"]
        checked = i18n.strings(lang)["notifyReasonExpectedAtLeast"] in text["text"]
        assert checked is step.endswith(".check")


def test_a_warning_on_a_table_step_names_the_table(tmp_path):
    chain = notify.Chain()
    steps = {
        "a": {"status": "done", "account": {}},
        "publish_2": {"status": "done", "account": {"warnings": [{"kind": "x"}]}},
    }
    chain.record("j", {"locations": {"publish_2": "serve.qa.two (line 4)"}}, steps)
    assert chain.jobs[0][3] == "serve.qa.two"
