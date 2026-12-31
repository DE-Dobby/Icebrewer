"""Fake services on this computer, for the examples of this folder.

    python fake_services.py

starts them on 127.0.0.1 and prints the connections to set. Two chains, one like
Bitcoin and one like Ethereum, get a new block every few seconds and now and
then replace their last blocks. A shop answers pages of orders changed since a
time, and a feed gives its latest items. Only the standard library is used.
"""

import hashlib
import json
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

KEY = "demo-key-4f9a1c7e2b"  # stands for the key in the address of a node
PAGE = 7


def digest(*parts):
    return hashlib.sha256("/".join(map(str, parts)).encode()).hexdigest()


class Chain:
    """Blocks by height. A block of another branch has another hash."""

    def __init__(self, name, blocks=0):
        self.name, self.branch, self.hashes = name, 0, []
        self.mine(blocks)

    def mine(self, count=1):
        for _ in range(count):
            parent = self.hashes[-1] if self.hashes else "0" * 64
            height = len(self.hashes)
            self.hashes.append(digest(self.name, self.branch, height, parent))

    def reorganise(self, depth, length=None):
        """Replace the last ``depth`` blocks with ``length`` others."""
        depth = min(depth, len(self.hashes) - 1)
        del self.hashes[len(self.hashes) - depth :]
        self.branch += 1
        self.mine(depth if length is None else length)

    def parent(self, height):
        return self.hashes[height - 1] if height else "0" * 64


class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.btc = Chain("btc", 30)
        self.eth = Chain("eth", 30)
        self.lag = 0  # how many blocks a node is behind
        self.fail = []  # HTTP statuses which the next requests get
        self.slow = 0.0  # seconds before each answer
        self.calls = 0
        self.orders = {}  # id -> order
        self.clock = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.sell(20)

    def sell(self, count=1, again=0):
        """``count`` new orders, and ``again`` old ones which change."""
        with self.lock:
            for i in [len(self.orders) + 1 + n for n in range(count)] + [
                random.randrange(1, len(self.orders) + 1) for _ in range(again)
            ]:
                self.clock += timedelta(seconds=40)
                old = self.orders.get(i, {"changes": -1})
                self.orders[i] = {
                    "id": i,
                    "amount": f"{(i * 37) % 900 + 1 + old['changes'] + 1}.50",
                    "changes": old["changes"] + 1,
                    "updated_at": self.clock.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }


def btc_block(chain, height):
    found = chain.hashes[height]
    count = int(found[:2], 16) % 3 + 1  # always the coinbase
    return {
        "hash": found,
        "height": height,
        "previousblockhash": chain.parent(height),
        "time": 1_750_000_000 + height * 600,
        "tx": [
            {
                "txid": digest(found, n),
                # Eight places, as a node writes bitcoins.
                "value": float(f"{int(digest(found, n)[:6], 16) / 1e8:.8f}"),
            }
            for n in range(count)
        ],
    }


def eth_block(chain, height):
    found = chain.hashes[height]
    count = int(found[:2], 16) % 3  # a block may hold no transaction
    return {
        "number": hex(height),
        "hash": "0x" + found,
        "parentHash": "0x" + chain.parent(height),
        "timestamp": hex(1_750_000_000 + height * 12),
        "transactions": [
            {
                "hash": "0x" + digest(found, n),
                "from": "0x" + digest("from", found, n)[:40],
                "to": "0x" + digest("to", found, n)[:40],
                # Larger than any number column holds.
                "value": hex(int(digest(found, n), 16)),
            }
            for n in range(count)
        ],
    }


def rpc(state, path, method, params):
    if path.startswith("/btc/"):
        chain = state.btc
        tip = len(chain.hashes) - 1 - state.lag
        if method == "getblockcount":
            return tip
        if method == "getblockhash":
            if not 0 <= params[0] <= tip:
                raise LookupError("Block height out of range")
            return chain.hashes[params[0]]
        if method == "getblock":
            return btc_block(chain, chain.hashes.index(params[0]))
    if path.startswith("/eth/"):
        chain = state.eth
        tip = len(chain.hashes) - 1 - state.lag
        if method == "eth_blockNumber":
            return hex(tip)
        if method == "eth_getBlockByNumber":
            height = int(params[0], 16)
            return eth_block(chain, height) if 0 <= height <= tip else None
    raise LookupError(f"Method not found: {method}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refused(self, state):
        with state.lock:
            state.calls += 1
            status = state.fail.pop(0) if state.fail else None
        if state.slow:
            time.sleep(state.slow)
        if status:
            self.answer(status, {"error": "not now"})
        elif KEY not in self.path:
            self.answer(401, {"error": "unknown key"})
        else:
            return False
        return True

    def do_POST(self):
        state = self.server.state
        length = int(self.headers.get("Content-Length") or 0)
        asked = json.loads(self.rfile.read(length))
        if self.refused(state):
            return
        with state.lock:
            try:
                result = rpc(state, self.path, asked["method"], asked["params"])
            except (LookupError, ValueError) as exc:
                self.answer(200, {"result": None, "error": {"message": str(exc)}})
                return
        self.answer(200, {"result": result, "error": None})

    def do_GET(self):
        state = self.server.state
        url = urlsplit(self.path)
        if self.refused(state):
            return
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        with state.lock:
            orders = sorted(state.orders.values(), key=lambda o: o["updated_at"])
            if url.path.startswith("/orders/"):
                since, page = query.get("updated_since", ""), int(query.get("page", 1))
                found = [o for o in orders if o["updated_at"] >= since]
                more = len(found) > page * PAGE
                self.answer(
                    200,
                    {
                        "items": found[(page - 1) * PAGE : page * PAGE],
                        "next_page": page + 1 if more else None,
                    },
                )
            elif url.path.startswith("/feed/"):
                self.answer(200, {"items": orders[-10:]})
            else:
                self.answer(404, {"error": "no such page"})


def serve(state=None, port=0):
    """The server, started in a thread of its own."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.state = state or State()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def connections(port):
    """The connection of each example, as environment variables."""
    base = f"http://127.0.0.1:{port}"
    return {
        f"ICEBREWER_CONNECTION_{name.upper()}": f"{base}/{path}/{KEY}"
        for name, path in (
            ("bitcoin_node", "btc"),
            ("ethereum_node", "eth"),
            ("shop", "orders"),
            ("news", "feed"),
        )
    }


def main():
    server = serve(port=8700)
    for name, value in connections(server.server_address[1]).items():
        print(f"export {name}='{value}'")
    print("Press Ctrl+C to stop.")
    state = server.state
    try:
        while True:
            time.sleep(3)
            with state.lock:
                for chain in (state.btc, state.eth):
                    if random.random() < 0.15:
                        chain.reorganise(random.randint(1, 3), random.randint(1, 4))
                    else:
                        chain.mine()
            state.sell(1, again=1)
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
