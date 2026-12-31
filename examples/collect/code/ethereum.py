"""Blocks and transactions of an Ethereum-like node, over JSON-RPC.

Amounts in wei reach far beyond any number column, so they are kept as text.
"""

import json
import urllib.request

import pyarrow as pa
from icebrewer import Position, ReplaceFrom

BLOCKS = pa.schema(
    [("number", pa.int64()), ("hash", pa.string()), ("time", pa.int64()),
     ("txs", pa.int32())]
)
TXS = pa.schema(
    [("number", pa.int64()), ("hash", pa.string()), ("sender", pa.string()),
     ("receiver", pa.string()), ("wei", pa.string())]
)


def rpc(node, method, *params):
    asked = json.dumps({"method": method, "params": params, "id": 1}).encode()
    request = urllib.request.Request(node, asked, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as answer:
        said = json.load(answer)
    if said.get("error"):
        raise RuntimeError(f"{method}: {said['error']['message']}")
    return said["result"]


def thin(known):
    last = known[-1][0]
    kept = []
    for number, found in known:
        step = 1
        while step * 8 <= last - number:
            step *= 2
        if last - number < 10 or number % step == 0:
            kept.append([number, found])
    return kept


def block_of(node, number):
    return rpc(node, "eth_getBlockByNumber", hex(number), True)


def collect(position=None, *, ethereum_node, per_run: int = 100):
    known = list((position or {}).get("hashes", []))
    tip = int(rpc(ethereum_node, "eth_blockNumber"), 16)
    if known and tip < known[-1][0]:
        return  # the node is behind
    while known and block_of(ethereum_node, known[-1][0])["hash"] != known[-1][1]:
        known.pop()
    if position and not known:
        raise ValueError("The chain changed further back than the blocks remembered")
    start = known[-1][0] + 1 if known else 0
    parent = known[-1][1] if known else None
    end = min(start + per_run, tip + 1)
    yield ReplaceFrom(start)
    for number in range(start, end):
        block = block_of(ethereum_node, number)
        if block is None or parent and block["parentHash"] != parent:
            end = tip + 1
            break
        row = {"number": number, "hash": block["hash"],
               "time": int(block["timestamp"], 16), "txs": len(block["transactions"])}
        txs = [
            {"number": number, "hash": tx["hash"], "sender": tx["from"],
             "receiver": tx["to"], "wei": str(int(tx["value"], 16))}
            for tx in block["transactions"]
        ]
        yield {
            "blocks": pa.Table.from_pylist([row], schema=BLOCKS),
            "txs": pa.Table.from_pylist(txs, schema=TXS),
        }
        parent = block["hash"]
        known = thin(known + [[number, parent]])
    yield Position(
        {"hashes": known},
        label=f"block {known[-1][0]:,}" if known else None,
        more=end <= tip,
    )
