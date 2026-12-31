"""A stand-in for an AI model on 127.0.0.1, which answers as a test says."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Fake(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.script = []  # One behaviour for each request, the last repeats.
        self.seen = []  # The bodies which were asked.
        self.paths = []
        self.show = None  # What /api/show says, None for a server without it.
        self.asked_show = []
        self.arrived = threading.Event()
        self.closed = threading.Event()  # The caller closed the line.
        self.release = threading.Event()
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/v1"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def say(self, *behaviours):
        """A behaviour is a text, or (kind, argument)."""
        self.script = list(behaviours)

    def next(self):
        return self.script.pop(0) if len(self.script) > 1 else self.script[0]

    def handle_error(self, request, address):
        pass

    def stop(self):
        self.release.set()
        self.shutdown()
        self.server_close()


def event(content=None, finish=None, **delta):
    if content is not None:
        delta["content"] = content
    choice = dict(index=0, delta=delta, finish_reason=finish)
    return b"data: " + json.dumps(dict(choices=[choice])).encode() + b"\n\n"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def start(self, status=200, mime="text/event-stream"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.end_headers()

    def put(self, data):
        self.wfile.write(data)
        self.wfile.flush()

    def do_POST(self):
        server = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/show":
            server.asked_show.append(json.loads(body))
            if server.show is None:
                return self.do_status(404)
            self.start(mime="application/json")
            return self.put(json.dumps(server.show).encode())
        server.seen.append(json.loads(body))
        server.paths.append(self.path)
        server.arrived.set()
        behaviour = server.next()
        kind, value = behaviour if isinstance(behaviour, tuple) else ("text", behaviour)
        try:
            getattr(self, "do_" + kind)(value)
        except (BrokenPipeError, ConnectionResetError):
            server.closed.set()

    def do_text(self, text):
        self.start()
        for i in range(0, len(text), 40):
            self.put(event(text[i : i + 40]))
        self.put(event(finish="stop"))
        self.put(b"data: [DONE]\n\n")

    def do_plain(self, text):
        """All at once, as a server which does not send in parts."""
        choice = dict(message=dict(content=text), finish_reason="stop")
        self.start(mime="application/json")
        self.put(json.dumps(dict(choices=[choice])).encode())

    def do_length(self, text):
        self.start()
        self.put(event(text))
        self.put(event(finish="length"))
        self.put(b"data: [DONE]\n\n")

    def do_cut(self, text):
        """The line closes before the reply says that it has ended."""
        self.start()
        self.put(event(text))

    def do_status(self, status):
        self.start(status, "application/json")
        self.put(b'{"error": "secret words of the server"}')

    def do_wait(self, text):
        """Says nothing until the test lets it, and notes a caller who left."""
        self.start()
        self.put(b": waiting\n\n")
        while not self.server.release.wait(0.05):
            self.put(b": waiting\n\n")
        self.do_rest(text)

    def do_rest(self, text):
        self.put(event(text, finish="stop"))
        self.put(b"data: [DONE]\n\n")

    def do_endless(self, text):
        self.start()
        while not self.server.release.is_set():
            self.put(event(text))
            time.sleep(0.001)

    def do_hang(self, seconds):
        """Nothing at all, not even a status."""
        self.server.release.wait(seconds)

    def do_raw(self, data):
        self.start()
        self.put(data)
