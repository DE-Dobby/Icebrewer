"""A server for the Model Context Protocol over standard input and output.

It offers one tool which searches the tables named when it was started, and
reads nothing else. Clients of revision 2026-07-28 send their version with
every request. Older ones open with initialize. Both are served.
"""

import json
import math
import os
import queue
import signal
import sys
import threading
import traceback
from importlib.metadata import version

from . import storage, vectors
from .connect import opened
from .i18n import strings, translate_error
from .retrieval import search, source

MODERN = "2026-07-28"
# 2025-03-26 is left out, since it requires batches of messages.
LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")
_META = "io.modelcontextprotocol/"
TOOL = "search_documents"
LIMIT = 5
# More pieces than this would fill the whole context of the model.
MOST = 50


class Refused(Exception):
    """A request answered with an error of the protocol."""

    def __init__(self, code, text, data=None):
        super().__init__(text)
        self.error = dict(code=code, message=text)
        if data is not None:
            self.error["data"] = data


class Job:
    def __init__(self, request, modern):
        self.request, self.modern, self.cancelled = request, modern, False


def check(root, tables):
    """What would make every search fail is said before the client connects."""
    try:
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError:
        raise ValueError("Install icebrewer[vectors]") from None
    models = set()
    with opened(root) as cat:
        for table in tables:
            storage.name(table)
            names = cat.load_table(table).schema().column_names
            if "vector" not in names:
                raise ValueError(
                    f"Table {table} has no vectors. "
                    "Search a table loaded after an Embed step"
                )
            if not {*vectors.NEW.meta, "vector_column"} <= set(names):
                raise ValueError("Expected a vector table")
            first = cat.load_table(table).scan(
                selected_fields=("vector_model",), limit=1
            )
            for name in first.to_arrow()["vector_model"].to_pylist():
                if name in vectors.MODELS:
                    models.add(vectors.MODELS[name])
    return models


class Server:
    def __init__(self, root, tables, lang, output):
        self.root, self.tables, self.lang, self.output = root, tables, lang, output
        self.words = strings(lang)
        self.initialized = False
        self.jobs = queue.Queue()
        self.live = {}
        # Held while a message is written and while a request is cancelled.
        self.lock = threading.RLock()

    def info(self):
        return dict(name="icebrewer", version=version("icebrewer"))

    def send(self, message):
        line = json.dumps(
            dict(jsonrpc="2.0", **message), ensure_ascii=False, separators=(",", ":")
        )
        # Some readers take these two for the end of a line.
        line = line.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        # Only a lone surrogate cannot be written, and this is its JSON escape.
        data = memoryview(line.encode("utf-8", "backslashreplace") + b"\n")
        with self.lock:
            try:
                while data:
                    data = data[os.write(self.output, data) :]
            except OSError:  # The client has left.
                stop(0)

    def result(self, request_id, value, modern):
        if modern:
            value = dict(
                resultType="complete",
                **value,
                _meta={_META + "serverInfo": self.info()},
            )
        self.send(dict(id=request_id, result=value))

    def tool(self):
        words = self.words
        properties = dict(
            question=dict(
                type="string", minLength=1, description=words["mcpArgQuestion"]
            ),
            limit=dict(
                type="integer",
                minimum=1,
                maximum=MOST,
                default=LIMIT,
                description=words["mcpArgLimit"],
            ),
        )
        required = ["question"]
        if len(self.tables) > 1:
            properties["table"] = dict(
                type="string", enum=self.tables, description=words["mcpArgTable"]
            )
            required.append("table")
        text = dict(type=["string", "null"])
        piece = dict(
            path=text,
            heading=text,
            page=dict(type=["integer", "string", "null"]),
            text=dict(type="string"),
        )
        return dict(
            name=TOOL,
            title=words["mcpTitle"],
            description=words["mcpDescription"].format(tables=", ".join(self.tables)),
            inputSchema=dict(
                type="object",
                properties=properties,
                required=required,
                additionalProperties=False,
            ),
            outputSchema=dict(
                type="object",
                properties=dict(
                    pieces=dict(
                        type="array",
                        items=dict(
                            type="object",
                            properties=piece,
                            required=["path", "text"],
                        ),
                    ),
                    message=dict(type="string"),
                ),
                required=["pieces"],
            ),
            annotations=dict(readOnlyHint=True, openWorldHint=False),
        )

    def arguments(self, given):
        allowed = ["question", "limit"] + ["table"] * (len(self.tables) > 1)
        for name in given:
            if name not in allowed:
                raise ValueError(
                    f"Unknown argument {name}. The tool takes {', '.join(allowed)}"
                )
        question = given.get("question")
        if question is None:
            raise ValueError("Enter words to search for")
        if not isinstance(question, str):
            raise ValueError("The argument question must be text")
        limit, most = given.get("limit", LIMIT), MOST
        if isinstance(limit, float) and limit.is_integer():
            limit = int(limit)
        if type(limit) is not int or not 1 <= limit <= most:
            raise ValueError(
                f"The argument limit must be a whole number from 1 to {most}"
            )
        table = given.get("table") if len(self.tables) > 1 else self.tables[0]
        if table not in self.tables:
            raise ValueError(
                f"The argument table must be one of {', '.join(self.tables)}"
            )
        return table, question, limit

    def found(self, table, question, limit):
        with opened(self.root) as cat:
            rows = search(cat, table, question, limit)

        def text(value):
            return None if value is None else str(value)

        pieces = []
        for row in rows:
            page = row.get("page")
            piece = dict(
                path=text(row["path"]),
                # A row without text is not the word "None".
                text=text(row["text"]) or "",
            )
            if "heading" in row:
                piece["heading"] = text(row["heading"])
            if "page" in row:
                piece["page"] = page if type(page) is int else text(page)
            pieces.append(piece)
        return pieces

    def call(self, arguments):
        try:
            table, question, limit = self.arguments(arguments)
            pieces = self.found(table, question, limit)
        except Exception as exc:
            if not isinstance(exc, ValueError):
                traceback.print_exc()
            said = translate_error(str(exc), self.lang) or type(exc).__name__
            return dict(content=[dict(type="text", text=said)], isError=True)
        blocks = []
        for number, piece in enumerate(pieces, 1):
            said = f"[{number}] {source(piece, self.words)}".rstrip()
            blocks.append(said + "\n" + piece["text"])
        # A client may hand the model structuredContent alone, so whatever is to
        # be known stands there, also that there is nothing and why.
        found = dict(pieces=pieces)
        if not pieces:
            found["message"] = self.words["mcpNothing"].format(table=table)
            blocks = [found["message"]]
        # A block for each piece: one which holds "[2] other.md" stays one.
        return dict(
            content=[dict(type="text", text=said) for said in blocks],
            structuredContent=found,
            isError=False,
        )

    def work(self):
        """Load the model, then answer the searches one after another."""
        failed = None
        try:
            for model in self.models:
                vectors.tokenizer(model)
                vectors.session(model)
        except Exception as exc:
            failed = exc
            traceback.print_exc()
        while True:
            job = self.jobs.get()
            if job.cancelled:
                continue
            request_id, params = job.request["id"], job.request["params"]
            try:
                if failed is not None:
                    said, failed = translate_error(str(failed), self.lang), None
                    value = dict(content=[dict(type="text", text=said)], isError=True)
                else:
                    value = self.call(params.get("arguments", {}))
                with self.lock:
                    if not job.cancelled:
                        self.result(request_id, value, job.modern)
            except Exception as exc:  # The next question is still answered.
                traceback.print_exc()
                self.send(
                    dict(id=request_id, error=dict(code=-32603, message=str(exc)))
                )
            finally:
                key = (type(request_id), request_id)
                with self.lock:
                    if self.live.get(key) is job:
                        del self.live[key]

    def cancel(self, params):
        request_id = params.get("requestId") if isinstance(params, dict) else None
        if isinstance(request_id, (str, int, float)):
            with self.lock:
                if job := self.live.get((type(request_id), request_id)):
                    job.cancelled = True

    def receive(self, line):
        if not line.strip():
            return
        try:
            message = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            self.send(dict(error=dict(code=-32700, message="Parse error")))
            return
        request_id = message.get("id") if isinstance(message, dict) else None
        usable = isinstance(request_id, (str, int, float)) and not (
            isinstance(request_id, bool)
            or (isinstance(request_id, float) and not math.isfinite(request_id))
        )
        answer_to = dict(id=request_id) if usable else {}
        try:
            if isinstance(message, list):
                raise Refused(-32600, "Batches of messages are not supported")
            if not isinstance(message, dict):
                raise Refused(-32600, "A message must be a JSON object")
            method = message.get("method")
            if method is None and ("result" in message or "error" in message):
                return  # A response, though nothing was asked of the client.
            if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
                raise Refused(-32600, "Expected a JSON-RPC 2.0 request with a method")
            if "id" not in message:  # A notification is never answered.
                if method == "notifications/cancelled":
                    self.cancel(message.get("params"))
                return
            if not usable:
                raise Refused(-32600, "The request ID must be a string or a number")
            self.request(method, message)
        except Refused as exc:
            self.send(dict(**answer_to, error=exc.error))

    def request(self, method, message):
        request_id, params = message["id"], message.get("params", {})
        if not isinstance(params, dict):
            raise Refused(-32602, "params must be an object")
        meta = params.get("_meta")
        key = _META + "protocolVersion"
        modern = isinstance(meta, dict) and key in meta
        if modern:
            requested = meta[key]
            if requested != MODERN:
                if not isinstance(requested, str):
                    raise Refused(-32602, key + " must be a string")
                raise Refused(
                    -32022,
                    "Unsupported protocol version",
                    dict(supported=[MODERN], requested=requested),
                )
            if not isinstance(meta.get(_META + "clientCapabilities"), dict):
                raise Refused(-32602, f"_meta needs {_META}clientCapabilities")
        elif method == "initialize":
            requested = params.get("protocolVersion")
            if not isinstance(requested, str):
                raise Refused(-32602, "initialize needs protocolVersion")
            self.initialized = True
            self.result(
                request_id,
                dict(
                    protocolVersion=requested if requested in LEGACY else LEGACY[0],
                    capabilities=dict(tools={}),
                    serverInfo=self.info(),
                ),
                False,
            )
            return
        elif method == "ping":
            self.result(request_id, {}, False)
            return
        elif not self.initialized:
            raise Refused(
                -32602,
                f"_meta needs {key}. A client of an earlier protocol version "
                "sends initialize first",
            )
        # Cached lists are for one client, since they name its tables.
        cache = dict(ttlMs=3_600_000, cacheScope="private") if modern else {}
        if method == "server/discover" and modern:
            self.result(
                request_id,
                dict(supportedVersions=[MODERN], capabilities=dict(tools={}), **cache),
                modern,
            )
        elif method == "tools/list":
            if params.get("cursor") is not None:
                raise Refused(-32602, "Invalid cursor")
            self.result(request_id, dict(tools=[self.tool()], **cache), modern)
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str):
                raise Refused(-32602, "name must be a string")
            if name != TOOL:
                raise Refused(-32602, f"Unknown tool: {name}")
            if not isinstance(params.get("arguments", {}), dict):
                raise Refused(-32602, "arguments must be an object")
            job = Job(dict(message, params=params), modern)
            with self.lock:
                self.live[type(request_id), request_id] = job
            self.jobs.put(job)
        else:
            raise Refused(-32601, f"Method not found: {method}")


def stop(code):
    """End at once. A search which is running is not waited for."""
    if sys.stderr is not None:
        try:
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
    os._exit(code)


def _streams():
    """Keep standard input and output for the messages alone. Whatever a
    library reads finds nothing, and whatever it prints goes to stderr."""
    try:
        os.fstat(2)
    except OSError:  # Closed, as by "2>&-".
        nowhere = os.open(os.devnull, os.O_WRONLY)
        if nowhere != 2:
            os.dup2(nowhere, 2)
            os.close(nowhere)
    incoming, output = os.dup(0), os.dup(1)
    nowhere = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nowhere, 0)
    os.close(nowhere)
    os.dup2(2, 1)
    if sys.stderr is None:
        sys.stderr = open(2, "w", encoding="utf-8", errors="replace", closefd=False)
    sys.stdout = sys.stderr
    return os.fdopen(incoming, "rb"), output


def serve(root, tables, lang):
    incoming, output = _streams()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda signum, frame: os._exit(128 + signum))
    tables = list(dict.fromkeys(tables))
    models = check(root, tables)
    server = Server(root, tables, lang, output)
    server.models = models

    threading.Thread(target=server.work, daemon=True).start()
    try:
        for line in incoming:
            server.receive(line)
    except Exception:
        traceback.print_exc()
        stop(1)
    # A message which is being written is finished, unless nobody reads it.
    server.lock.acquire(timeout=1)
    stop(0)
