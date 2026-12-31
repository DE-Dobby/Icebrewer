import assert from "node:assert/strict";
import test from "node:test";
import { notConnected, tablesForCheck } from "./loose.ts";
import type { Graph } from "./types.ts";

const step = (t: string, more = {}) => ({ t, ...more }) as any;
const graph = (): Graph => ({
  N: { orders: step("file"), paid: step("filt"), daily: step("agg"), t: step("load") },
  E: [["orders", "paid"], ["paid", "daily"], ["daily", "t"]],
});
const opened = JSON.stringify({ orders: { type: "file", inputs: [] }, paid: { type: "filter", inputs: ["orders"] },
  daily: { type: "aggregate", inputs: ["paid"] }, t: { type: "load", inputs: ["daily"] } });

test("a check beside the line stands aside, also one which was saved so", () => {
  const g = graph();
  g.N.check = step("chk");
  g.E.push(["paid", "check"]);
  assert.deepEqual(notConnected(g, opened), [{ key: "check", check: true }]);
  assert.deepEqual(tablesForCheck(g), ["t"]);
  // Between the step and its table it is in its place.
  g.E = [["orders", "paid"], ["paid", "daily"], ["daily", "check"], ["check", "t"]];
  assert.deepEqual(notConnected(g, opened), []);
});

test("a new step aside waits, and one which the file had does not", () => {
  const g = graph();
  g.N.big = step("filt");
  g.N.more = step("sql");
  g.E.push(["orders", "big"], ["big", "more"]);
  assert.deepEqual(notConnected(g, opened), [{ key: "more", check: false }]);
  const had = JSON.stringify({ ...JSON.parse(opened), big: { type: "filter", inputs: ["orders"] }, more: { type: "sql", inputs: ["big"] } });
  assert.deepEqual(notConnected(g, had), []);
  // While it is put on a line it is said of by itself.
  g.N.more = step("sql", { insert: { a: "big", b: "daily", i: 0 } });
  g.N.big = step("filt", { insert: { a: "orders", b: "paid", i: 0 } });
  assert.deepEqual(notConnected(g, opened), []);
});
