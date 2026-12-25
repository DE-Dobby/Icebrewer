import assert from "node:assert/strict";
import { test } from "node:test";
import { sumCalcExpr, sumFreeName, sumProblem, sumPropose, sumRead, sumSettings, sumSplit, use } from "./model.ts";

const kinds: Record<string, string> = { int64: "int", string: "text", date32: "date", "timestamp[us]": "time" };
const words = new Set(["order"]);
use({
  columnKind: (t) => kinds[t] ?? "other",
  sqlName: (n) => `"${n}"`,
  sqlBare: (n) => /^[a-z_][a-z0-9_]*$/.test(n) && !words.has(n),
  sqlWords: words,
});
const columns = [{ name: "shop", type: "string" }, { name: "amount", type: "int64" }, { name: "at", type: "timestamp[us]" }];
const step = (group: string, metrics: string, more = {}) => ({ c: [["", group], ["", metrics]], ...more });

test("settings read as rows and write the same text", () => {
  const n = step("shop", "total: SUM( amount )\nrows: count(*)");
  const state = sumRead(n, columns)!;
  assert.deepEqual(state.groups.map((g: any) => g.col), ["shop"]);
  assert.deepEqual(state.calcs.map((c: any) => [c.fn, c.col]), [["sum", "amount"], ["count", ""]]);
  assert.deepEqual(sumSettings(state), {
    group: "shop", groupMap: undefined, metrics: "total: SUM( amount )\nrows: count(*)", metricMap: undefined,
  });
});

test("a date cut and a formula keep their meaning", () => {
  const state = sumRead(step("", "x: sum(amount) * 2", { groupMap: [["day", "date_trunc('day', at)"]] }), columns)!;
  assert.equal(state.groups[0].unit, "day");
  assert.equal(state.calcs[0].sql, true);
  assert.equal(sumCalcExpr({ fn: "distinct", col: "Order Id" }), 'count(DISTINCT "Order Id")');
});

test("text which rows cannot say stays text", () => {
  assert.equal(sumRead(step("lower(shop)", ""), columns)!.text, "lower(shop)");
  assert.equal(sumRead(step("shop", "no colon"), columns), null);
  assert.equal(sumSplit("a, f(b)"), null);
});

test("the first unfinished row is named", () => {
  const state = { groups: [], calcs: [{ fn: "sum", col: "shop", name: "a" }] };
  assert.equal(sumProblem(state, columns)!.code, "type");
  assert.equal(sumProblem({ groups: [], calcs: [] }, columns)!.code, "none");
});

test("a proposed name is free", () => {
  const state = { groups: [], calcs: [{ name: "total_amount" }, { fn: "sum", col: "amount", name: "", auto: true }] };
  sumPropose(state, state.calcs[1]);
  assert.equal(state.calcs[1].name, "total_amount_2");
  assert.equal(sumFreeName(state, null, "x"), "x");
});
