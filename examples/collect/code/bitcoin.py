"""Blocks and transactions of a Bitcoin-like node, over JSON-RPC.

The position is the hashes of blocks which were read, so that a reorganisation
is found: the step goes back to the last block the node still has and replaces
everything above it.
"""

import json
import urllib.request
from decimal import Decimal

import pyarrow as pa
from icebrewer import Position, ReplaceFrom

BLOCKS = pa.schema(
    [("height", pa.int64()), ("hash", pa.string()), ("time", pa.int64()),
     ("txs", pa.int32())]
)
TXS = pa.schema(
    [("height", pa.int64()), ("txid", pa.string()), ("value", pa.decimal128(20, 8))]
)


def rpc(node, method, *params):
    asked = json.dumps({"method": method, "params": params, "id": 1}).encode()
    request = urllib.request.Request(node, asked, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as answer:
        said = json.load(answer, parse_float=Decimal)
    if said.get("error"):
        raise RuntimeError(f"{method}: {said['error']['message']}")
    return said["result"]


def thin(known):
    """The last 10 hashes, then ever fewer further back."""
    last = known[-1][0]
    kept = []
    for height, found in known:
        step = 1
        while step * 8 <= last - height:
            step *= 2
        if last - height < 10 or height % step == 0:
            kept.append([height, found])
    return kept


def collect(
    position=None,
    *,
    bitcoin_node,
    start_height: int = 0,
    per_run: int = 100,
    confirmations: int = 0,
):
    known = list((position or {}).get("hashes", []))  # [[height, hash], ...]
    tip = rpc(bitcoin_node, "getblockcount") - confirmations
    if tip < (known[-1][0] if known else start_height):
        return  # nothing yet, or the node is behind
    while known and rpc(bitcoin_node, "getblockhash", known[-1][0]) != known[-1][1]:
        known.pop()  # find where the branches parted
    if position and not known:
        raise ValueError("The chain changed further back than the blocks remembered")
    start = known[-1][0] + 1 if known else start_height
    parent = known[-1][1] if known else None
    end = min(start + per_run, tip + 1)
    yield ReplaceFrom(start)
    for height in range(start, end):
        block = rpc(bitcoin_node, "getblock", rpc(bitcoin_node, "getblockhash", height), 2)
        if parent and block["previousblockhash"] != parent:
            end = tip + 1  # changed while reading: the next run finds where
            break
        row = {"height": height, "hash": block["hash"], "time": block["time"],
               "txs": len(block["tx"])}
        txs = [
            {"height": height, "txid": tx["txid"], "value": Decimal(tx["value"])}
            for tx in block["tx"]
        ]
        yield {
            "blocks": pa.Table.from_pylist([row], schema=BLOCKS),
            "txs": pa.Table.from_pylist(txs, schema=TXS),
        }
        parent = block["hash"]
        known = thin(known + [[height, parent]])
    yield Position(
        {"hashes": known},
        label=f"block {known[-1][0]:,}" if known else None,
        more=end <= tip,
    )
