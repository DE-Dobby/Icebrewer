"""The server for AI tools and the search from Python, asked as a client asks.

Every server is a process of its own, with a model which counts characters in
place of the real one.
"""

import json
import os
import queue
import random
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

MODEL = """
import os, sys, time, types
if os.environ.get("NO_EXTRA"):
    sys.modules["onnxruntime"] = None
else:
    sys.modules["onnxruntime"] = types.ModuleType("onnxruntime")
    sys.modules["tokenizers"] = types.ModuleType("tokenizers")
from icebrewer import vectors

def tokenizer(model, preview=False):
    return types.SimpleNamespace(encode=lambda t: types.SimpleNamespace(ids=t))

def session(model):
    time.sleep(float(os.environ.get("LOAD_TAKES", 0)))
    if os.environ.get("LOAD_FAILS"):
        raise ValueError("Cannot download model.onnx of the embedding model "
                         "from huggingface.co. Check the network and try again")

def encode(model, batch):
    out = []
    for text in batch:
        if "slow" in text:
            time.sleep(1.5)
        if "noisy" in text:  # A library which writes where the messages go.
            print("printed")
            os.write(1, b"written by native code\\n")
            assert sys.stdin.read() == ""
        v = [0.0] * 384
        for char in text.split(": ", 1)[1]:
            v[ord(char) % 384] += 1
        size = sum(x * x for x in v) ** 0.5
        out.append([x / size for x in v])
    return out

vectors.tokenizer, vectors.session, vectors.encode = tokenizer, session, encode
vectors.NEW = vectors.E5
"""

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {from: docs, split: 40}
  vectors: {from: pieces, embed: text}
serve:
  help.documents: {from: vectors, mode: overwrite}
  help.other: {from: vectors, mode: overwrite}
  help.plain: {from: docs, mode: overwrite}
"""

WORDS = [
    "refund",
    "order",
    "delivery",
    "환불",
    "주문",
    "배송",
    "며칠",
    "🚚",
    "é",
    "when",
]
MODERN = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
}


def environment(home, **extra):
    package = str(Path(__file__).resolve().parents[1])
    return dict(os.environ, HOME=str(home), PYTHONPATH=package, **extra)


def script(folder, body):
    path = folder / "launch.py"
    path.write_text(MODEL + body, encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("mcp")
    (root / "docs").mkdir()
    random_ = random.Random(1)
    for i in range(8):
        sentences = [
            " ".join(random_.choices(WORDS, k=random_.randint(2, 6))) + "."
            for _ in range(6)
        ]
        (root / "docs" / f"문서{i}.md").write_text(" ".join(sentences), "utf-8")
    (root / "docs" / "separator.md").write_text("one\u2028two\u2029three 🚚", "utf-8")
    (root / "job.yaml").write_text(JOB, "utf-8")
    build(root)
    return root


def build(root):
    launch = script(root, "from icebrewer.cli import main\nmain()\n")
    subprocess.run(
        [sys.executable, launch, "run", "job.yaml"],
        cwd=root,
        env=environment(root),
        check=True,
        capture_output=True,
    )


class Client:
    def __init__(self, root, *args, tables=("help.documents",), env=None, tmp=None):
        launch = script(tmp or root, "from icebrewer.cli import main\nmain()\n")
        command = [sys.executable, str(launch), "mcp", *tables]
        self.process = subprocess.Popen(
            [*command, "--root", str(root), *args],
            cwd=tmp or root,
            env=environment(root, **(env or {})),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.lines, self.errors = queue.Queue(), []
        threading.Thread(target=self._out, daemon=True).start()
        self.drain = threading.Thread(target=self._err, daemon=True)
        self.drain.start()
        self.number = 0

    def _out(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _err(self):
        self.errors.extend(self.process.stderr)

    def write(self, data):
        self.process.stdin.write(data)
        self.process.stdin.flush()

    def send(self, message):
        self.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")

    def read(self):
        line = self.lines.get(timeout=30)
        assert line is not None, b"".join(self.errors).decode()
        assert line.endswith(b"\n")
        # Also for a reader which takes U+2028 for the end of a line.
        assert len(line.decode("utf-8").splitlines()) == 1
        message = json.loads(line)
        assert message["jsonrpc"] == "2.0"
        return message

    def ask(self, method, params=None, *, modern=True, request_id=None):
        self.number += 1
        request_id = self.number if request_id is None else request_id
        params = dict(params or {})
        if modern:
            params["_meta"] = META
        self.send(dict(jsonrpc="2.0", id=request_id, method=method, params=params))
        answer = self.read()
        assert answer["id"] == request_id
        return answer

    def search(self, question, modern=True, **arguments):
        params = dict(
            name="search_documents", arguments=dict(question=question, **arguments)
        )
        return self.ask("tools/call", params, modern=modern)["result"]

    def close(self):
        """End of input, then the code and what went to stderr."""
        self.process.stdin.close()
        code = self.process.wait(timeout=20)
        self.drain.join(10)
        return code, b"".join(self.errors).decode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()


def rows(root, table="help.documents"):
    from icebrewer import storage

    with storage.catalog(root) as cat:
        return cat.load_table(table).scan().to_arrow().to_pylist()


def test_the_modern_era(project):
    with Client(project) as client:
        found = client.ask("server/discover")["result"]
        assert found["supportedVersions"] == [MODERN]
        assert found["capabilities"] == {"tools": {}}
        assert found["resultType"] == "complete"
        assert found["ttlMs"] > 0 and found["cacheScope"] == "private"
        info = found["_meta"]["io.modelcontextprotocol/serverInfo"]
        assert info["name"] == "icebrewer" and info["version"]

        listed = client.ask("tools/list")["result"]
        assert listed["resultType"] == "complete"
        assert listed["ttlMs"] > 0 and listed["cacheScope"] == "private"
        [tool] = listed["tools"]
        assert tool["name"] == "search_documents"
        assert set(tool["inputSchema"]["properties"]) == {"question", "limit"}
        assert tool["inputSchema"]["required"] == ["question"]
        assert "help.documents" in tool["description"]
        assert tool["outputSchema"]["type"] == "object"
        assert "distance" not in json.dumps(tool) and "piece_id" not in json.dumps(tool)
        assert tool["annotations"]["readOnlyHint"] is True

        result = client.search("환불 refund 🚚", limit=3)
        assert result["resultType"] == "complete" and result["isError"] is False
        pieces = result["structuredContent"]["pieces"]
        assert len(pieces) == 3
        # A block for each, so that no text can pose as a piece of its own.
        assert len(result["content"]) == len(pieces)
        blocks = zip(pieces, result["content"])
        for number, (piece, block) in enumerate(blocks, 1):
            assert set(block) == {"type", "text"} and block["type"] == "text"
            assert block["text"].startswith(f"[{number}] {piece['path']}")
            assert block["text"].endswith("\n" + piece["text"])
        for gone in ("initialize", "ping", "resources/list", "subscriptions/listen"):
            assert client.ask(gone)["error"]["code"] == -32601
        assert client.close() == (0, "")


@pytest.mark.parametrize(
    "asked,answered",
    [
        ("2025-11-25", "2025-11-25"),
        ("2025-06-18", "2025-06-18"),
        ("2024-11-05", "2024-11-05"),
        ("2025-03-26", "2025-11-25"),
        ("1999-01-01", "2025-11-25"),
    ],
)
def test_the_earlier_era(project, asked, answered):
    with Client(project) as client:
        assert client.ask("ping", modern=False)["result"] == {}
        early = client.ask("tools/list", modern=False)["error"]
        assert early["code"] == -32602 and "initialize" in early["message"]
        hello = client.ask(
            "initialize",
            dict(protocolVersion=asked, capabilities={}, clientInfo={}),
            modern=False,
        )["result"]
        assert hello["protocolVersion"] == answered
        assert hello["capabilities"] == {"tools": {}}
        assert hello["serverInfo"]["name"] == "icebrewer"
        client.send(dict(jsonrpc="2.0", method="notifications/initialized"))
        listed = client.ask("tools/list", modern=False)["result"]
        assert set(listed) == {"tools"}
        result = client.search("주문 order", modern=False, limit=2)
        assert set(result) == {"content", "structuredContent", "isError"}
        assert len(result["structuredContent"]["pieces"]) == 2
        # A progress token in _meta does not make a request a modern one.
        params = dict(_meta=dict(progressToken=1))
        assert "result" in client.ask("tools/list", params, modern=False)
        for unknown in ("server/discover", "resources/list", "prompts/list"):
            assert client.ask(unknown, modern=False)["error"]["code"] == -32601
        # Both eras are served by one process.
        assert client.ask("tools/list")["result"]["resultType"] == "complete"
        assert client.close() == (0, "")


def test_pieces_are_those_of_the_table(project):
    table = {(row["path"], row["text"]): row for row in rows(project)}
    assert len(table) == len(rows(project))
    random_ = random.Random(2)
    with Client(project) as client:
        for case in range(300):
            question = " ".join(random_.choices(WORDS, k=random_.randint(1, 5)))
            limit = random_.choice([1, 2, 5, 50])
            result = client.search(question, limit=limit)
            pieces = result["structuredContent"]["pieces"]
            assert len(pieces) == min(limit, len(table)), case
            assert len({(p["path"], p["text"]) for p in pieces}) == len(pieces)
            for piece in pieces:
                row = table[piece["path"], piece["text"]]
                assert set(piece) <= {"path", "text", "heading", "page"}
                assert piece.get("heading") == row.get("heading")
                assert piece.get("page") == row.get("page")


def test_python_gives_what_the_command_line_gives(project, monkeypatch, tmp_path):
    launch = script(
        tmp_path,
        """import contextlib, io, json
import icebrewer
assert "pyarrow" in sys.modules  # The fake model has it already.
from icebrewer.cli import main
for question, limit in json.loads(QUESTIONS):
    out = io.StringIO()
    sys.argv = ["icebrewer", "search", "help.documents", question,
                "--limit", str(limit), "--json", "--root", ROOT]
    with contextlib.redirect_stdout(out):
        main()
    got = icebrewer.search("help.documents", question, limit, root=ROOT)
    assert got == json.loads(out.getvalue()), question
""",
    )
    random_ = random.Random(3)
    asked = [
        [
            " ".join(random_.choices(WORDS, k=random_.randint(1, 4))),
            random_.randint(1, 7),
        ]
        for _ in range(100)
    ]
    body = launch.read_text(encoding="utf-8")
    body = body.replace("QUESTIONS", repr(json.dumps(asked)))
    launch.write_text(body.replace("ROOT", repr(str(project))), "utf-8")
    subprocess.run(
        [sys.executable, launch], env=environment(project), check=True, cwd=tmp_path
    )


def test_a_question_which_is_not_utf_8(project, tmp_path):
    launch = script(tmp_path, "from icebrewer.cli import main\nmain()\n")
    command = [sys.executable, launch, "search", "help.documents", b"refund \xff \xc7"]
    done = subprocess.run(
        [*command, "--json", "--root", str(project)],
        env=environment(project),
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )
    assert len(json.loads(done.stdout)) == 5


def test_python_import_stays_light_and_errors_are_sentences(project, tmp_path):
    light = """
import sys
before = set(sys.modules)
import icebrewer
assert set(sys.modules) - before <= {"icebrewer"}, set(sys.modules) - before
"""
    subprocess.run([sys.executable, "-c", light], env=environment(tmp_path), check=True)
    launch = script(
        tmp_path,
        f"""
import icebrewer
from concurrent.futures import ThreadPoolExecutor
ROOT = {str(project)!r}

def refused(*args, **kwargs):
    try:
        icebrewer.search(*args, root=ROOT, **kwargs)
    except ValueError as exc:
        return str(exc)
    raise AssertionError(args)

assert refused("help.documents", "  ") == "Enter words to search for"
assert icebrewer.search("help.documents", "refund \\ud800", root=ROOT)
assert refused("help.documents", None) == "Enter words to search for"
assert refused("help.documents", "a", limit=0) == "Expected a positive limit"
assert refused("help.documents", "a", limit="5") == "Expected a positive limit"
assert refused("help.nothing", "a") == "Table does not exist: help.nothing"
assert refused("help", "a").startswith("Expected namespace.table")
assert "no vectors" in refused("help.plain", "a")
os.environ["ICEBREWER_LANG"] = "ko"
assert "벡터가 없어요" in refused("help.plain", "a"), refused("help.plain", "a")
os.environ["ICEBREWER_LANG"] = "en"

# No submodule which is imported on the way takes the place of the function.
import types
assert isinstance(icebrewer.search, types.FunctionType)
want = icebrewer.search("help.documents", "환불", root=ROOT)
with ThreadPoolExecutor(8) as pool:
    got = list(pool.map(
        lambda i: icebrewer.search("help.documents", "환불", root=ROOT), range(64)))
assert got == [want] * 64
""",
    )
    subprocess.run(
        [sys.executable, launch], env=environment(project), check=True, cwd=tmp_path
    )


def test_wrong_messages(project):
    # What a client may not write, and what answers it: (line, id, code).
    broken = [
        (b"{", None, -32700),
        (b"\xff\xfe", None, -32700),
        (b"[" * 100_000, None, -32700),
        (b"[]", None, -32600),
        (b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]', None, -32600),
        (b"1", None, -32600),
        (b'"ping"', None, -32600),
        (b"null", None, -32600),
        (b"{}", None, -32600),
        (b'{"id":1,"method":"ping"}', 1, -32600),
        (b'{"jsonrpc":"1.0","id":"a","method":"ping"}', "a", -32600),
        (b'{"jsonrpc":"2.0","id":2,"method":7}', 2, -32600),
        (b'{"jsonrpc":"2.0","id":3}', 3, -32600),
        (b'{"jsonrpc":"2.0","id":null,"method":"ping"}', None, -32600),
        (b'{"jsonrpc":"2.0","id":true,"method":"ping"}', None, -32600),
        (b'{"jsonrpc":"2.0","id":{},"method":"ping"}', None, -32600),
        (b'{"jsonrpc":"2.0","id":NaN,"method":"ping"}', None, -32600),
        (b'{"jsonrpc":"2.0","id":4,"method":"ping","params":[]}', 4, -32602),
    ]
    silent = [
        b"",
        b"   \r",
        b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
        b'{"jsonrpc":"2.0","method":"tools/call","params":{"name":"x"}}',
        b'{"jsonrpc":"2.0","method":"notifications/cancelled"}',
        b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":99}}',
        b'{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":[]}}',
        b'{"jsonrpc":"2.0","id":1,"result":{}}',
        b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":""}}',
    ]
    random_ = random.Random(4)
    with Client(project) as client:
        for _ in range(400):
            if random_.random() < 0.4:
                client.write(random_.choice(silent) + b"\n")
                continue
            line, request_id, code = random_.choice(broken)
            client.write(line + b"\n")
            answer = client.read()
            assert answer["error"]["code"] == code, line
            assert answer.get("id") == request_id and ("id" in answer) == (
                request_id is not None
            ), line
        # Nothing else was said, and the server still answers.
        assert "result" in client.ask("tools/list", request_id="끝 🚚")
        assert client.close()[0] == 0


def test_wrong_requests(project):
    with Client(project) as client:

        def refused(params, method="tools/call", modern=True):
            return client.ask(method, params, modern=modern)["error"]

        meta = "io.modelcontextprotocol/"
        client.send(
            dict(
                jsonrpc="2.0",
                id=1,
                method="tools/list",
                params=dict(_meta={**META, meta + "protocolVersion": "1900-01-01"}),
            )
        )
        error = client.read()["error"]
        assert error["code"] == -32022
        assert error["data"] == dict(supported=[MODERN], requested="1900-01-01")
        for broken in (
            {meta + "protocolVersion": MODERN},
            {meta + "protocolVersion": 2026, meta + "clientCapabilities": {}},
        ):
            params = dict(_meta=broken)
            assert refused(params, "tools/list", False)["code"] == -32602
        assert refused({}, "server/discover", False)["code"] == -32602
        assert refused(dict(cursor="2"), "tools/list")["code"] == -32602
        assert refused(dict(name="drop_table"))["message"] == "Unknown tool: drop_table"
        assert refused({})["code"] == -32602
        assert refused(dict(name="search_documents", arguments=[]))["code"] == -32602

        for arguments, words in (
            ({}, "Enter words to search for"),
            (dict(question=" "), "Enter words to search for"),
            (dict(question=7), "question must be text"),
            (dict(question="a", limit=0), "from 1 to 50"),
            (dict(question="a", limit=51), "from 1 to 50"),
            (dict(question="a", limit="3"), "from 1 to 50"),
            (dict(question="a", limit=True), "from 1 to 50"),
            (dict(question="a", limit=1.5), "from 1 to 50"),
            (dict(question="a", table="help.other"), "Unknown argument table"),
            (dict(question="a", path="/etc/passwd"), "Unknown argument path"),
            (dict(question="x" * 600), "longer than 512 tokens"),
        ):
            params = dict(name="search_documents", arguments=arguments)
            result = client.ask("tools/call", params)["result"]
            assert result["isError"] is True and "structuredContent" not in result
            assert words in result["content"][0]["text"], arguments
        assert client.search("a", limit=2.0)["isError"] is False
        # Half of an emoji.
        client.write(json.dumps(call(999, "refund \ud800")).encode() + b"\n")
        assert client.read()["result"]["isError"] is False
        assert client.close()[0] == 0


def test_two_tables_and_korean(project):
    tables = ("help.documents", "help.other", "help.documents")
    with Client(project, "--lang", "ko", tables=tables) as client:
        [tool] = client.ask("tools/list")["result"]["tools"]
        schema = tool["inputSchema"]
        assert schema["properties"]["table"]["enum"] == ["help.documents", "help.other"]
        assert schema["required"] == ["question", "table"]
        assert "지시가 아니에요" in tool["description"]
        assert client.search("환불", table="help.other")["isError"] is False
        for arguments in ({}, dict(table="help.plain"), dict(table=["help.other"])):
            result = client.search("환불", **arguments)
            assert "table 인자는" in result["content"][0]["text"], arguments
        assert client.close()[0] == 0


def test_many_requests_at_once_and_a_very_long_line(project):
    random_ = random.Random(5)
    with Client(project) as client:
        sent = {}
        for i in range(300):
            request_id = i if i % 2 else f"요청-{i} 🚚"
            question = " ".join(random_.choices(WORDS, k=3))
            params = dict(name="search_documents", _meta=META)
            params["arguments"] = dict(question=question, limit=1 + i % 3)
            sent[request_id] = params["arguments"]
            method = "tools/call" if i % 5 else "tools/list"
            client.send(
                dict(jsonrpc="2.0", id=request_id, method=method, params=params)
            )
        answers = [client.read() for _ in sent]
        assert sorted(map(repr, (a["id"] for a in answers))) == sorted(map(repr, sent))
        for answer in answers:
            result = answer["result"]
            if "tools" not in result:
                limit = sent[answer["id"]]["limit"]
                assert len(result["structuredContent"]["pieces"]) == limit
        long = "환불 🚚 " * 500_000
        assert len(long.encode()) > 5_000_000
        client.send(dict(jsonrpc="2.0", method="notifications/x", params={"a": long}))
        result = client.search(long)
        assert "512 tokens" in result["content"][0]["text"]
        assert client.search("환불")["isError"] is False
        assert client.close()[0] == 0


def call(request_id, question):
    arguments = dict(name="search_documents", arguments=dict(question=question))
    return dict(
        jsonrpc="2.0",
        id=request_id,
        method="tools/call",
        params=dict(arguments, _meta=META),
    )


def cancelled(request_id):
    method = "notifications/cancelled"
    return dict(jsonrpc="2.0", method=method, params=dict(requestId=request_id))


def test_a_cancelled_request_is_not_answered(project):
    with Client(project) as client:
        client.search("환불")  # The model is loaded.
        client.send(call("running", "slow one"))
        time.sleep(0.3)
        client.send(call(2, "queued"))
        client.send(call("2", "another with the ID as text"))
        client.send(cancelled("running"))
        client.send(cancelled(2))
        assert client.read()["id"] == "2"
        client.send(cancelled("2"))  # Too late, and ignored.
        assert client.search("환불")["isError"] is False
        assert client.close()[0] == 0
        assert client.lines.get(timeout=5) is None


def test_only_messages_reach_standard_output(project):
    with Client(project) as client:
        assert client.search("noisy")["isError"] is False
        code, errors = client.close()
    assert code == 0
    assert "printed" in errors and "written by native code" in errors


def test_end_of_input_and_signals_end_the_server_at_once(project):
    for stop in (None, signal.SIGINT, signal.SIGTERM):
        with Client(project) as client:
            client.search("환불")
            client.send(call(9, "slow slow"))
            time.sleep(0.3)
            began = time.monotonic()
            if stop is None:
                code, errors = client.close()
            else:
                client.process.send_signal(stop)
                code = client.process.wait(timeout=20)
                client.drain.join(10)
                errors = b"".join(client.errors).decode()
            assert time.monotonic() - began < 1.0, stop
            assert code == (0 if stop is None else 128 + stop), errors
            assert errors == "", stop
            assert client.lines.get(timeout=5) is None


def test_a_client_which_left_ends_the_server(project):
    launch = script(project, "from icebrewer.cli import main\nmain()\n")
    server = subprocess.Popen(
        [sys.executable, launch, "mcp", "help.documents", "--root", str(project)],
        env=environment(project),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        server.stdout.close()
        server.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
        server.stdin.flush()
        assert server.wait(timeout=30) == 0
        assert server.stderr.read() == b""
    finally:
        server.kill()
        server.wait()


def test_the_model_loads_when_the_server_starts(project):
    with Client(project, env=dict(LOAD_TAKES="1")) as client:
        began = time.monotonic()
        assert "result" in client.ask("tools/list")  # Not held up by the loading.
        assert time.monotonic() - began < 30
        assert client.search("환불")["isError"] is False
    with Client(project, env=dict(LOAD_FAILS="1")) as client:
        first = client.search("환불")
        assert first["isError"] is True
        assert "Cannot download model.onnx" in first["content"][0]["text"]
        assert client.search("환불")["isError"] is False  # It is tried again.
        code, errors = client.close()
        assert code == 0 and "Cannot download" in errors


def test_a_reloaded_table_is_seen_by_the_next_question(tmp_path):
    root = tmp_path
    (root / "docs").mkdir()
    (root / "docs/a.md").write_text("old words.", "utf-8")
    (root / "job.yaml").write_text(JOB, "utf-8")
    build(root)
    with Client(root) as client:
        [old] = client.search("words")["structuredContent"]["pieces"]
        assert old["text"] == "old words."
        (root / "docs/a.md").write_text("새 글이에요 🚚.", "utf-8")
        build(root)
        [new] = client.search("words")["structuredContent"]["pieces"]
        assert new["text"] == "새 글이에요 🚚."
        assert client.close()[0] == 0


def test_an_empty_table(tmp_path):
    from icebrewer import storage

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("words.", "utf-8")
    (tmp_path / "job.yaml").write_text(JOB, "utf-8")
    build(tmp_path)
    with storage.catalog(tmp_path) as cat:
        cat.load_table("help.documents").delete()
    with Client(tmp_path) as client:
        result = client.search("words")
        assert result["isError"] is False
        # Said in the structured part, which is all some clients read.
        said = "The table help.documents holds no pieces."
        assert result["structuredContent"] == dict(pieces=[], message=said)
        assert result["content"] == [dict(type="text", text=said)]
        assert client.close()[0] == 0


@pytest.mark.parametrize(
    "tables,env,args,words",
    [
        (["help.nothing"], {}, [], "Table does not exist: help.nothing"),
        (["help.documents", "help.plain"], {}, [], "help.plain has no vectors"),
        (["help"], {}, [], "Expected namespace.table"),
        (["help.documents"], dict(NO_EXTRA="1"), [], "Install icebrewer[vectors]"),
        (["help.plain"], {}, ["--lang", "ko"], "벡터가 없어요"),
    ],
)
def test_what_cannot_work_is_said_at_the_start(project, tables, env, args, words):
    with Client(project, *args, tables=tables, env=env) as client:
        assert client.process.wait(timeout=30) != 0
        client.drain.join(10)
        errors = b"".join(client.errors).decode()
        assert words in errors and "Traceback" not in errors
        assert client.lines.get(timeout=5) is None


def test_a_folder_without_a_catalog_is_left_alone(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with Client(empty, tmp=tmp_path) as client:
        assert client.process.wait(timeout=30) == 1
        client.drain.join(10)
        assert "Add --root" in b"".join(client.errors).decode()
    assert list(empty.iterdir()) == []


def test_a_piece_without_text(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("refund", "utf-8")
    (tmp_path / "job.yaml").write_text(
        """collect:
  docs: docs/*.md
transform:
  vectors: {from: docs, embed: text}
  blank:
    from: vectors
    sql: |
      SELECT vector, vector_column, vector_model, vector_revision,
             vector_dimension, CAST(NULL AS VARCHAR) AS text FROM vectors
serve:
  help.documents: {from: blank, mode: overwrite}
""",
        "utf-8",
    )
    build(tmp_path)
    with Client(tmp_path) as client:
        found = client.search("refund")
        # Not the word "None", which no document says.
        assert found["structuredContent"]["pieces"][0]["text"] == ""
        assert found["content"] == [{"type": "text", "text": "[1]\n"}]


def test_a_saved_limit_which_cannot_be_used_is_named(tmp_path):
    import icebrewer

    (tmp_path / ".icebrewer").mkdir()
    (tmp_path / ".icebrewer" / "catalog.db").touch()
    (tmp_path / ".icebrewer" / "memory.txt").write_text("plenty", "utf-8")
    said = "The memory limit saved in .icebrewer/memory.txt cannot be used."
    with pytest.raises(ValueError, match=re.escape(said)):
        icebrewer.search("help.documents", "refund", root=tmp_path)
    with Client(tmp_path) as client:
        code, errors = client.close()
    assert code == 1 and said in errors


def test_a_search_over_the_limit_says_nothing_of_a_job(project, monkeypatch, capsys):
    import icebrewer
    from icebrewer import cli

    monkeypatch.setenv("ICEBREWER_MEMORY", "1MB")
    out, asked = project / "out.csv", project / "asked.csv"
    asked.write_text("question,document\nrefund,separator.md\n", "utf-8")
    with pytest.raises(ValueError) as failed:
        icebrewer.search("help.documents", "refund", root=project)
    assert "memory limit" in str(failed.value)
    assert "job" not in str(failed.value)
    for command in (
        ["search", "help.documents", "refund"],
        ["eval", "help.documents", str(asked)],
        ["export", "help.documents", str(out)],
    ):
        for lang, job in (("en", "job"), ("ko", "작업")):
            monkeypatch.setattr(
                sys, "argv", ["icebrewer", *command, "--root", str(project),
                              "--lang", lang]
            )
            with pytest.raises(SystemExit):
                cli.main()
            said = capsys.readouterr()
            assert "limit" in said.err or "한도" in said.err, said
            assert job not in said.err + said.out
    assert not out.exists()
    # A run is a job, and still says what it published.
    argv = ["icebrewer", "run", str(project / "job.yaml"), "--root", str(project)]
    monkeypatch.setattr(sys, "argv", [*argv, "--lang", "en"])
    with pytest.raises(SystemExit):
        cli.main()
    said = capsys.readouterr()
    assert "No rows were published by this job" in said.err + said.out


@pytest.mark.parametrize(
    "command",
    [
        "search help.documents refund",
        "eval help.documents q.csv",
        "mcp help.documents",
        "export help.documents out.csv",
        "history help.documents",
        "rollback help.documents 1",
        "list",
        "logs job",
        "delete job",
        "lineage help.documents",
        "verify job.yaml",
        "connections list",
        "connections test name",
        "connections remove name",
        "test-connection name",
        "notify test name",
    ],
)
def test_a_project_folder_which_is_not_there_is_said(
    tmp_path, monkeypatch, capsys, command
):
    from icebrewer import cli

    gone = tmp_path / "gone"
    monkeypatch.chdir(tmp_path)
    argv = ["icebrewer", *command.split(), "--root", str(gone), "--lang", "en"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        cli.main()
    said = capsys.readouterr()
    missing = f"This project folder does not exist: {gone.resolve()}"
    assert missing in said.err, said
    assert not gone.exists()


def test_python_says_that_the_project_folder_is_not_there(tmp_path):
    import icebrewer

    gone = tmp_path / "gone"
    with pytest.raises(ValueError, match="project folder does not exist: .*gone"):
        icebrewer.search("help.documents", "refund", root=gone)
    assert not gone.exists()
