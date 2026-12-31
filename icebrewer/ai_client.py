"""One reply of the AI for a draft of a job.

The reply arrives in parts, has a limit of length and of time, and Cancel
closes the line, so that the model stops. Nothing here logs or keeps a request
or a reply.
"""

import http.client
import json
import ssl
import threading
from urllib.parse import urlsplit

from . import answers, connections

# The longest answer which is asked for, in tokens, and the most which is read
# of one, whatever the server does with the limit it is told.
MAX_TOKENS = 6000
MAX_CHARS = 60_000
MAX_BYTES = 4_000_000
TOTAL = 180  # Seconds for one request.
OLLAMA = 11434


class Trouble(Exception):
    """Why there is no reply: a state of the page, and a sentence by its key."""

    def __init__(self, state, key, **words):
        super().__init__(key)
        self.state, self.key, self.words = state, key, words

    def said(self, strings):
        return strings[self.key].format(**self.words)


def stopped():
    return Trouble("cancelled", "aiJobCancelled")


def native_ollama(ai):
    """Ollama's own protocol is the one which can be told how much it must
    read. Its other one cuts the start of a long request off, rules first."""
    url = urlsplit(ai["endpoint"])
    return url.port == OLLAMA and url.path.rstrip("/") in ("", "/v1")


def thinks_low(ai, cancel):
    """Whether Ollama says this model can be asked to think little. A model
    which thinks at length can use up the whole answer before it writes one."""
    url = urlsplit(ai["endpoint"])
    try:
        conn, target, headers = answers.connection(
            dict(ai, endpoint=f"{url.scheme}://{url.netloc}"), "/api/show", True
        )
        try:
            conn.connect()
            conn.sock.settimeout(answers.LISTING)
            cancel.watch(conn.sock)
            body = json.dumps(dict(model=ai["model"])).encode()
            conn.request("POST", target, body, headers)
            response = conn.getresponse()
            if response.status != 200:
                return False
            shown = json.loads(response.read(MAX_BYTES))
        finally:
            conn.close()
        levels = (shown.get("thinking") or {}).get("values")
        if isinstance(levels, list):
            return "low" in levels
        # An Ollama which lists no levels says only that the model thinks.
        return "thinking" in (shown.get("capabilities") or [])
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError):
        return False


def request(ai, messages, max_tokens, temperature, think=False):
    """The path and the body of one request."""
    hosted = urlsplit(ai["endpoint"]).hostname in connections.HOSTED
    if native_ollama(ai):
        size = sum(len(m["content"]) for m in messages)
        # A character of Korean is about 0.6 of a token.
        wanted = size * 2 // 3 + max_tokens
        context = next((n for n in (8192, 16384, 32768) if n >= wanted), 65536)
        options = dict(num_predict=max_tokens, num_ctx=context)
        if temperature:
            options["temperature"] = 0
        body = dict(
            model=ai["model"], messages=messages, stream=True, options=options
        )
        if think:
            body["think"] = "low"
        return "/api/chat", body
    body = dict(model=ai["model"], messages=messages, stream=True)
    new = urlsplit(ai["endpoint"]).hostname == "api.openai.com"
    body["max_completion_tokens" if new else "max_tokens"] = max_tokens
    # Some hosted models refuse a temperature.
    if temperature and not hosted:
        body["temperature"] = 0
    return "/chat/completions", body


def chat(
    ai, messages, cancel, *,
    max_tokens=MAX_TOKENS, total=TOTAL, progress=None, little=True,
):
    """The text of one reply. ``cancel`` is an ``answers.Cancel``, its own for
    each request. ``progress`` is told how many characters have arrived.
    ``little`` asks a model which can to think little."""
    temperature = True
    think = little and native_ollama(ai) and thinks_low(ai, cancel)
    while True:
        try:
            return _chat(
                ai, messages, cancel, max_tokens, total, progress, temperature, think
            )
        except Trouble as trouble:
            # A server which does not know a setting says so with 400 or 422.
            if trouble.words.get("status") not in (400, 422) or cancel.why:
                raise
            if think:
                think = False
            elif temperature and "temperature" in request(
                ai, messages, max_tokens, True
            )[1]:
                temperature = False
            else:
                raise


def _chat(ai, messages, cancel, max_tokens, total, progress, temperature, think):
    words = dict(host=urlsplit(ai["endpoint"]).netloc, model=ai["model"])

    def fail(state, key, **more):
        raise Trouble(state, key, **words, **more)

    path, body = request(ai, messages, max_tokens, temperature, think)
    target_ai = ai
    if path == "/api/chat":
        url = urlsplit(ai["endpoint"])
        target_ai = dict(ai, endpoint=f"{url.scheme}://{url.netloc}")
    try:
        conn, target, headers = answers.connection(target_ai, path, True)
    except ValueError as exc:
        raise Trouble("failed", "aiJobText", text=str(exc)) from None
    headers["Accept"] = "text/event-stream, application/x-ndjson, application/json"
    late = threading.Timer(total, cancel.cancel, ["slow"])
    late.daemon = True

    def gone():
        if cancel.why == "slow":
            fail("slow", "aiJobSlow", seconds=total)
        raise stopped()

    reply = Reply(words, progress)
    try:
        late.start()
        if cancel.why:
            gone()
        conn.connect()
        conn.sock.settimeout(total)
        cancel.watch(conn.sock)
        conn.request("POST", target, json.dumps(body).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            if cancel.why:
                gone()
            refused(response.status, fail)
        reply.read(response, cancel)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        if cancel.why:
            gone()
        if isinstance(exc, ssl.SSLError):
            fail("unreachable", "connAITLS")
        if isinstance(exc, TimeoutError):
            fail("slow", "aiJobSlow", seconds=total)
        if reply.received or reply.events:
            fail("cut", "aiJobCutLine")
        fail("unreachable", "connAINothing")
    finally:
        late.cancel()
        conn.close()
    # A line which was shut down can look like the end of a short reply.
    if cancel.why:
        gone()
    return reply.text(fail)


def parses(line):
    """Whether one line of a reply is whole."""
    line = line.removeprefix(b"data:").strip()
    try:
        return line == b"[DONE]" or json.loads(line) is not None
    except (ValueError, RecursionError):
        return False


def refused(status, fail):
    """The error of a status. What the server says is not repeated: it may hold
    the key."""
    if 300 <= status < 400:
        fail("failed", "connAIRedirect")
    if status in (401, 403):
        fail("failed", "connAIKey")
    if status == 404:
        fail("failed", "connAIModel")
    if status == 429:
        fail("failed", "connAIBusy")
    fail("failed", "aiJobStatus", status=status)


class Reply:
    """The parts of a reply, put together and held to the limits."""

    def __init__(self, words, progress):
        self.words, self.progress = words, progress
        self.parts, self.received, self.bytes = [], 0, 0
        self.finish, self.done = None, False
        # Whether the server began to reply as one which sends in parts does.
        self.events = False

    def fail(self, state, key, **more):
        raise Trouble(state, key, **self.words, **more)

    def add(self, content, thought=None):
        for value in (content, thought):
            if value is not None and not isinstance(value, str):
                self.fail("failed", "connAIForm")
        if content:
            self.parts.append(content)
        self.received += len(content or "") + len(thought or "")
        if self.received > MAX_CHARS:
            self.fail("cut", "aiJobCutLong")
        if self.progress:
            self.progress(self.received)

    def read(self, response, cancel):
        kind = (response.headers.get("Content-Type") or "").partition(";")[0]
        if kind.strip().lower() == "application/json":
            # A server which does not send in parts answers with all at once.
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                self.fail("cut", "aiJobCutLong")
            return self.whole(self.decoded(data))
        while not self.done and not cancel.why:
            line = response.readline(MAX_BYTES + 1)
            if not line:
                return
            self.bytes += len(line)
            if self.bytes > MAX_BYTES:
                self.fail("cut", "aiJobCutLong")
            whole = line.endswith(b"\n")
            line = line.strip()
            # A line which stops in its middle: the server went away.
            if not whole and line.startswith((b"data:", b"{")) and not parses(line):
                self.events = True
                return
            if line.startswith((b"data:", b"{")):
                self.events = True
            if line.startswith(b"data:"):
                line = line[5:].strip()
                if line == b"[DONE]":
                    self.done = True
                elif line:
                    self.part(self.decoded(line))
            elif line.startswith(b"{"):
                self.line(self.decoded(line))

    def decoded(self, data):
        try:
            value = json.loads(data)
        except (ValueError, RecursionError):
            self.fail("failed", "connAIForm")
        if not isinstance(value, dict):
            self.fail("failed", "connAIForm")
        if value.get("error"):
            self.fail("failed", "aiJobServerError")
        return value

    def part(self, value):
        """One event of the OpenAI protocol."""
        try:
            choices = value.get("choices") or []
            if not choices:
                return  # Such as a last event which holds the token counts.
            choice = choices[0]
            delta = choice.get("delta") or {}
            self.add(
                delta.get("content"),
                delta.get("reasoning_content") or delta.get("reasoning"),
            )
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
        except (AttributeError, TypeError, IndexError, KeyError):
            self.fail("failed", "connAIForm")

    def line(self, value):
        """One line of Ollama's own protocol."""
        message = value.get("message")
        if not isinstance(message, dict):
            self.fail("failed", "connAIForm")
        self.add(message.get("content"), message.get("thinking"))
        if value.get("done"):
            self.done = True
            self.finish = value.get("done_reason") or "stop"

    def whole(self, value):
        if isinstance(value.get("message"), dict):
            self.line(dict(value, done=value.get("done", True)))
            return
        try:
            choice = value["choices"][0]
            self.add(choice["message"].get("content"))
            self.finish = choice.get("finish_reason") or "stop"
        except (AttributeError, TypeError, IndexError, KeyError):
            self.fail("failed", "connAIForm")
        self.done = True

    def text(self, fail):
        if self.finish in ("length", "max_tokens"):
            written = answers.spoken("".join(self.parts))
            fail("cut", "aiJobCutLong" if written else "aiJobCutThought")
        if self.finish == "content_filter":
            fail("failed", "aiJobFiltered")
        # A line which closed before the server said that it had ended.
        if not (self.done or self.finish):
            if not (self.received or self.events):
                fail("failed", "connAIForm")
            fail("cut", "aiJobCutLine")
        text = answers.spoken("".join(self.parts))
        if not text:
            fail("failed", "connAIEmpty")
        return text
