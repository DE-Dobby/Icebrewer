import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { linkProblem, reach } from "./graph.ts";
import { openGraph, serialize } from "./model.ts";
import { put, uses } from "./runDateRules.ts";

useStrings(JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8")));

const steps = {
  orders: { type: "file", x: 10, y: 20, path: "orders.csv", mode: "all" },
  paid: { type: "filter", x: 10, y: 140, condition: "amount > 100", inputs: ["orders"] },
};

test("an opened job is written back with its steps and lines", () => {
  const graph = openGraph(steps, {});
  assert.deepEqual(graph.E, [["orders", "paid"]]);
  const written = serialize(graph);
  assert.equal(written.orders.path, "orders.csv");
  assert.equal(written.paid.condition, "amount > 100");
  assert.deepEqual(written.paid.inputs, ["orders"]);
});

test("a line which closes a circle is refused", () => {
  const graph = openGraph(steps, {});
  assert.equal(reach(graph.E, "orders", "paid"), true);
  assert.ok(linkProblem(graph, "paid", "orders") !== "");
});

test("the run date takes the place of a date or of the star in a path", () => {
  assert.equal(put("in/2026-01-31.csv", null), "in/{run_date}.csv");
  assert.equal(put("in/a_20260131.csv", null), "in/a_{run_date:%Y%m%d}.csv");
  assert.equal(put("in/*.csv", null), "in/{run_date}.csv");
  assert.equal(put("in/sales.csv.gz", null), "in/sales_{run_date}.csv.gz");
  assert.equal(uses("day = $run_date"), true);
  assert.equal(uses("note = '$run_date'"), false);
});

test("a split step's overlap stays its own setting", () => {
  const graph = openGraph({
    docs: { type: "file", x: 10, y: 20, path: "docs/*.md", mode: "all" },
    pieces: { type: "split", x: 10, y: 140, split: 500, overlap: 50, inputs: ["docs"] },
  }, {});
  assert.equal(graph.N.pieces.overlap, undefined);
  assert.equal(serialize(graph).pieces.overlap, 50);
});
