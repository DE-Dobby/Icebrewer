import assert from "node:assert/strict";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { takeOutput } from "./graph.ts";
import { openGraph, serialize } from "./model.ts";

useStrings(new Proxy({} as Record<string, string>, { get: (_, key) => String(key) }));

const node = (output: string) => ({ type: "collect", collect: "chain", x: 1, y: 2, inputs: [], code: "code/a.py", tables: ["blocks", "txs"], output, connections: ["node"] });
const load = (input: string, table: string) => ({ type: "load", table, mode: "upsert", key: "id", x: 3, y: 4, inputs: [input] });

test("the nodes of a collect step are one card, and are written back as they were", () => {
  const steps = { "chain.blocks": node("blocks"), "chain.txs": node("txs"), a: load("chain.blocks", "d.blocks"), b: load("chain.txs", "d.txs") };
  const graph = openGraph(steps, {});
  assert.deepEqual(Object.keys(graph.N), ["chain", "a", "b"]);
  assert.deepEqual(graph.E, [["chain", "a", "blocks"], ["chain", "b", "txs"]]);
  const written = serialize(graph);
  assert.deepEqual(Object.keys(written), ["chain.blocks", "chain.txs", "a", "b"]);
  assert.deepEqual([written.a.inputs, written.b.inputs], [["chain.blocks"], ["chain.txs"]]);
  assert.equal(written["chain.txs"].output, "txs");
});

test("a step which reads two tables of one collect step keeps both", () => {
  const steps = { "chain.blocks": node("blocks"), "chain.txs": node("txs"), j: { type: "join", key: "h", x: 1, y: 1, inputs: ["chain.txs", "chain.blocks"] } };
  assert.deepEqual(serialize(openGraph(steps, {})).j.inputs, ["chain.txs", "chain.blocks"]);
});

test("a line which says no table of several is kept as one which no run takes", () => {
  const graph = openGraph({ "chain.blocks": node("blocks"), "chain.txs": node("txs"), a: load("chain.blocks", "d.a") }, {});
  graph.E[0] = ["chain", "a"];
  const written = serialize(graph);
  assert.deepEqual(written.a.inputs, ["chain"]);
  // A draft of it opens again.
  assert.deepEqual(openGraph(written, {}).E, [["chain", "a"]]);
});

test("a new line takes the only table which nothing reads yet", () => {
  const graph = openGraph({ "chain.blocks": node("blocks"), "chain.txs": node("txs"), a: load("chain.blocks", "d.a") }, {});
  graph.E.push(["chain", "b"]);
  takeOutput(graph, "chain", "b");
  assert.deepEqual(graph.E[1], ["chain", "b", "txs"]);
  // With none or several left, the person chooses.
  graph.E.push(["chain", "c"]);
  takeOutput(graph, "chain", "c");
  assert.deepEqual(graph.E[2], ["chain", "c"]);
});

test("one table is a node named after the step", () => {
  const one = { ...node(""), tables: null, output: null };
  const written = serialize(openGraph({ chain: one, a: load("chain", "d.a") }, {}));
  assert.deepEqual(written.a.inputs, ["chain"]);
  assert.equal(written.chain.output, null);
});

test("a load in replace_from mode keeps its column and how far back it reaches", () => {
  const steps = { "chain.blocks": node("blocks"), "chain.txs": node("txs"), a: { type: "load", table: "d.blocks", mode: "replace_from", column: "height", max_back: 100, x: 3, y: 4, inputs: ["chain.blocks"] } };
  const written = serialize(openGraph(steps, {})).a;
  assert.deepEqual([written.mode, written.column, written.max_back], ["replace_from", "height", 100]);
});
