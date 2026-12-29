import assert from "node:assert/strict";
import { test } from "node:test";
import { unchanged, withTyped } from "./ran.ts";

const job = (filter = "a > 1", more = {}) => JSON.stringify({
  orders: { type: "file", path: "o.csv", x: 0, y: 0, inputs: [] },
  paid: { type: "filter", filter, x: 0, y: 0, inputs: ["orders"], ...more },
  total: { type: "sql", query: "q", x: 0, y: 0, inputs: ["paid"] },
});
const same = (now: string) => [...unchanged(job(), now)];

test("a step which differs takes itself and what reads it", () => {
  assert.deepEqual(same(job("a > 2")), ["orders"]);
  assert.deepEqual(same(job()), ["orders", "paid", "total"]);
});
test("a name and a place change nothing of what a step did", () => {
  assert.deepEqual(same(job("a > 1", { name: "Paid", x: 9, y: 9 })), ["orders", "paid", "total"]);
});
test("the run date is read by every step", () => {
  assert.deepEqual(same(job().replace(/^\{/, '{"$run_date":{"days":1},')), []);
});
test("code which is typed and not saved takes its step and what reads it", () => {
  const graph = job("q", { type: "python", code: "a.py" });
  assert.deepEqual([...unchanged(graph, withTyped(graph, (code) => code === "a.py"))], ["orders"]);
  assert.equal(unchanged(graph, withTyped(graph, () => false)).size, 3);
});
