import json
import logging
import socket
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from icebrewer import cli, jobs, notify

VARIABLE = "ICEBREWER_WEBHOOK_TEAM_SLACK"
# Every piece of the address that must never be shown.
PATH = "/services/TAAAA/BBBBB/secrettoken?key=querytoken"
PARTS = ("services", "TAAAA", "BBBBB", "secrettoken", "querytoken", "127.0.0.1")


def hidden(text):
    assert not [part for part in PARTS if part in text], text


@pytest.fixture
def server(monkeypatch):
    """Answer each request with the next (status, delay) in answers."""
    calls, answers, release = [], [], threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(self.rfile.read(int(self.headers["Content-Length"])))
            status, delay = answers.pop(0) if answers else (200, 0)
            release.wait(delay)
            if status:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        url = f"http://127.0.0.1:{httpd.server_port}{PATH}"
        monkeypatch.setenv(VARIABLE, url)
        monkeypatch.setenv("ICEBREWER_LANG", "en")
        worker = threading.Thread(target=httpd.serve_forever, args=(0.01,))
        worker.start()
        try:
            yield calls, answers, url
        finally:
            release.set()
            httpd.shutdown()
            worker.join()


def failure(lang="en"):
    with pytest.raises(ValueError) as error:
        notify.test("team_slack", lang)
    hidden(str(error.value))
    return str(error.value)


def test_slow_answer_is_delivered(server):
    calls, answers, _ = server
    answers.append((200, 3))
    assert notify.test("team_slack") == "Test notification sent."
    assert len(calls) == 1


def test_no_answer_is_not_sent_again(server, monkeypatch):
    calls, answers, _ = server
    monkeypatch.setattr(notify, "TIMEOUT", 1, raising=False)
    answers.append((200, 30))
    started = time.monotonic()
    assert failure() == (
        "No answer from the webhook service in time. "
        "The message may still have arrived."
    )
    # Far below the 30 seconds of the answer, with room for a slow machine.
    assert time.monotonic() - started < 15
    time.sleep(1)
    assert len(calls) == 1


def test_dropped_answer_is_not_sent_again(server):
    calls, answers, _ = server
    answers.append((None, 0))
    assert "may still have arrived" in failure()
    assert len(calls) == 1


@pytest.mark.parametrize("status", [302, 400, 403, 404, 408, 410])
def test_final_status(server, status):
    calls, answers, _ = server
    answers.append((status, 0))
    assert failure() == f"The webhook service answered HTTP status {status}."
    assert len(calls) == 1


@pytest.mark.parametrize("status", [429, 500, 503])
def test_refused_for_now(server, status):
    calls, answers, _ = server
    answers.extend([(status, 0)] * 2)
    assert failure() == f"The webhook service answered HTTP status {status}."
    assert len(calls) == 2
    answers.append((status, 0))
    assert notify.test("team_slack") == "Test notification sent."
    assert len(calls) == 4


@pytest.mark.parametrize("status", [403, 404, 410, 400])
@pytest.mark.parametrize("host", ["hooks.slack.com", "hooks.slack-gov.com"])
def test_removed_slack_webhook(server, monkeypatch, host, status):
    calls, answers, url = server
    port = int(url.split(":")[2].split("/")[0])
    # Stands in for the TLS connection. Nothing leaves this machine.
    monkeypatch.setattr(
        notify.http.client,
        "HTTPSConnection",
        lambda _, __, timeout: HTTPConnection("127.0.0.1", port, timeout=timeout),
    )
    monkeypatch.setenv(VARIABLE, f"https://{host}{PATH}")
    answers.append((status, 0))
    error = failure()
    assert f"HTTP status {status}." in error
    assert ("removed or is wrong. Make a new one." in error) == (status != 400)
    assert len(calls) == 1


class Refused(HTTPConnection):
    attempts = 0

    def connect(self):
        type(self).attempts += 1
        super().connect()


def refuse(monkeypatch):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    monkeypatch.setenv(VARIABLE, f"http://127.0.0.1:{port}{PATH}")


def test_connection_refused(monkeypatch):
    refuse(monkeypatch)
    Refused.attempts = 0
    monkeypatch.setattr(notify.http.client, "HTTPConnection", Refused)
    assert failure() == "Could not connect to the webhook service."
    assert Refused.attempts == 2


def test_slow_connection_never_sends_late(server, monkeypatch):
    calls = server[0]
    finished = threading.Event()

    class Slow(HTTPConnection):
        def connect(self):
            time.sleep(0.5)  # As slow name resolution would.
            super().connect()

        def close(self):
            super().close()
            finished.set()

    monkeypatch.setattr(notify.http.client, "HTTPConnection", Slow)
    monkeypatch.setattr(notify, "TIMEOUT", 0.2, raising=False)
    assert failure() == "Could not connect to the webhook service."
    assert finished.wait(30)
    assert not calls


@pytest.mark.parametrize("value", [None, "", "  \n"])
def test_unset(monkeypatch, value):
    monkeypatch.delenv(VARIABLE, raising=False)
    if value is not None:
        monkeypatch.setenv(VARIABLE, value)
    assert failure() == f"The environment variable {VARIABLE} is not set."
    assert failure("ko") == f"{VARIABLE} 환경 변수가 설정되어 있지 않아요."


@pytest.mark.parametrize(
    "value",
    [
        "secrettoken",
        '"https://hooks.slack.com/services/secrettoken"',
        "http://example.invalid/secrettoken",
        "https://[secrettoken",
        "https://example.invalid:secrettoken",
        "https://user@example.invalid/secrettoken",
        "https://example.invalid/secret token",
        "https://example.invalid/one\nsecrettoken",
        "https://example.invalid/secrettoken-é",
    ],
)
def test_bad_value(monkeypatch, value):
    monkeypatch.setenv(VARIABLE, value)
    assert failure() == f"The value of {VARIABLE} is not an HTTPS address."


@pytest.mark.parametrize("around", [(" ", " "), ("", "\n"), ("\t", "\r\n")])
def test_value_is_trimmed(server, monkeypatch, around):
    calls, _, url = server
    monkeypatch.setenv(VARIABLE, around[0] + url + around[1])
    assert notify.test("team_slack") == "Test notification sent."
    assert len(calls) == 1


def command(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["icebrewer", *args])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code
    output = "".join(capsys.readouterr())
    hidden(output)
    return output


@pytest.mark.parametrize(
    "answer, english, korean",
    [
        ((404, 0), "HTTP status 404", "HTTP 상태 404"),
        ((None, 0), "may still have arrived", "전달됐을 수 있어요"),
        ("unset", "is not set", "설정되어 있지 않아요"),
        ("bad", "not an HTTPS address", "HTTPS 주소가 아니에요"),
        ("refused", "Could not connect", "연결하지 못했어요"),
    ],
)
def test_cli_names_the_reason(server, monkeypatch, capsys, answer, english, korean):
    if answer == "unset":
        monkeypatch.delenv(VARIABLE)
    elif answer == "bad":
        monkeypatch.setenv(VARIABLE, "secrettoken")
    elif answer == "refused":
        refuse(monkeypatch)
    for lang, expected in (("en", english), ("ko", korean)):
        for extra in ([], ["--json"]):
            if isinstance(answer, tuple):
                server[1].append(answer)
            output = command(
                monkeypatch, capsys, "--lang", lang, "notify", "test", "team_slack", *extra
            )
            # JSON reports stay in English.
            assert (english if extra else expected) in output
            if extra:
                assert json.loads(output)["error"]


@pytest.mark.parametrize(
    "lang, expected",
    [("en", "failed. The webhook service answered HTTP status 404."),
     ("ko", "못했어요. 웹훅 서비스가 HTTP 상태 404로 응답했어요.")],
)
def test_run_is_saved_first_and_warns_with_reason(
    server, monkeypatch, tmp_path, caplog, lang, expected
):
    calls, answers, _ = server
    answers.append((404, 0))
    (tmp_path / "data.csv").write_text("id\n1\n")
    path = tmp_path / "orders.yaml"
    path.write_text(
        "notify: {on: [success], to: team_slack}\n"
        "collect: {source: data.csv}\n"
        "serve: {sales.orders: {from: source, mode: append}}\n"
    )
    deliver, seen = notify.deliver, []

    def saved_then_deliver(*args):
        seen.extend(run["status"] for run in jobs.logs(tmp_path, "orders"))
        return deliver(*args)

    monkeypatch.setattr(notify, "deliver", saved_then_deliver)
    with caplog.at_level(logging.WARNING), notify.localized(lang):
        jobs.run(tmp_path, path, "first")
    assert seen == ["success"]
    assert jobs.logs(tmp_path, "orders")[0]["status"] == "success"
    assert expected in caplog.text and len(calls) == 1
    hidden(caplog.text + str(jobs.logs(tmp_path, "orders", "first")))
