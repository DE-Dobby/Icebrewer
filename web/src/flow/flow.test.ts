import assert from "node:assert/strict";
import test from "node:test";
import en from "../../../icebrewer/en.json" with { type: "json" };
import ko from "../../../icebrewer/ko.json" with { type: "json" };
import { useStrings } from "../core/i18n.ts";
import { state } from "../core/store.ts";
import type { Step } from "../core/types.ts";
import { flow, groups, offers, sourceOf, type FlowStep } from "./state.ts";
import { alerts, count, describe, size, stepMark, tableMark } from "./words.ts";

const say = (words: any) => useStrings({ ...words, ...words.raised });
say(en);
const step = (t: string, ...c: string[]) => ({ t, x: 0, y: 0, n: t, c: [...c, ...Array(6 - Math.min(6, c.length)).fill("")].map((v) => ["", v]), rules: [] }) as unknown as Step;
const ok = (more: Partial<FlowStep> = {}): FlowStep => ({ state: "ok", whole: true, ...more });
const mark = (n: Step, found: FlowStep) => stepMark(n, found);

test("a left join is never said to drop rows", () => {
  const join = (how: string, account: object) => mark(step("join", how, "id"), ok({ rows: 4, account }));
  assert.deepEqual(join("left", { unmatched_left: 1, unmatched_right: 2 }), { text: "1 unmatched", tone: "caution" });
  // More rows than before are worse than a missing partner.
  assert.match(join("inner", { unmatched_left: 1, added_left: 3 })!.text, /3/);
  assert.equal(join("left", { unmatched_left: 0, unmatched_right: 2 }), undefined);
  assert.equal(join("right", { unmatched_left: 0, unmatched_right: 2 })!.text, "2 unmatched");
  assert.equal(join("full", { unmatched_left: 1, unmatched_right: 2 })!.text, "3 unmatched");
});

test("what a table's rows become", () => {
  const table = (comparison: object) => tableMark(ok({ comparison }))?.text;
  assert.equal(table({ scope: "upsert", before: 42, incoming: 45, added: 3, changed: 2, removed: 0 }), "3 added · 2 changed");
  assert.equal(table({ scope: "overwrite", before: 3, incoming: 1200, totals: {} }), "3 rows → 1,200 rows");
  assert.equal(table({ scope: "append", before: 3, incoming: 5, totals: {} }), "5 added");
  assert.equal(table({ scope: "overwrite", before: 0, incoming: 5, totals: {} }), "5 added");
  assert.equal(table({ scope: "upsert", before: 3, incoming: 3, added: 0, changed: 0, removed: 0 }), "No changes");
  assert.equal(tableMark(ok()), undefined);
});

test("the figures of a step and of a part of its rows", () => {
  const file = step("file", "orders.csv", ""), filter = step("filt", "x > 1");
  assert.equal(count(file, ok({ rows: 1234567 })), "1,234,567 rows");
  assert.equal(count(file, ok({ whole: false, taken: 1000 })), "1,000 rows");
  assert.equal(count(file, undefined), "");
  assert.equal(count(step("load"), ok({ after: 45 })), "45 rows");
  assert.equal(count(step("chk"), ok({ checks: [{ ok: true }] })), "Passed");
  assert.equal(count(step("chk"), { state: "error", checks: [{ ok: true }, { ok: false }] }), "Failed");
  assert.equal(mark(filter, ok({ account: { removed: 6 } }))!.text, "6 dropped");
  // What a part of the rows lost is not said as if it were all.
  assert.equal(mark(filter, ok({ whole: false, taken: 4, account: { removed: 6 } }))!.text, "Some rows");
  assert.match(mark(file, ok({ whole: false, taken: 1000, bytes: 302_000_000 }))!.text, /^302 MB/);
  assert.equal(mark(step("load"), { state: "deferred", why: "part" })!.text, "Needs all rows");
  assert.equal(size(10), "1 KB");
});

function graph() {
  state.N = { orders: step("file", "orders.csv", ""), paid: step("filt", "status = 'paid'"), check: step("chk", "id", "1"), table: step("load", "qa.t", "upsert", "id"), named: step("join", "left", "id") };
  state.E = [["orders", "paid"], ["paid", "named"], ["orders", "named"], ["named", "check"], ["check", "table"]] as any;
  Object.assign(flow, { read: "auto", scope: null, steps: {}, done: {}, errors: [] });
}

test("tables come first and each group follows the graph", () => {
  graph();
  assert.deepEqual(groups().map((group) => group.keys), [["table"], ["orders"], ["paid", "named", "check"]]);
  assert.equal(sourceOf("table"), "named");
  assert.equal(sourceOf("check"), "named");
});

test("only what was left out is offered", () => {
  graph();
  assert.deepEqual(offers(), []);
  Object.assign(flow, { scope: "all", steps: { table: ok() } });
  assert.deepEqual(offers(), []);
  flow.steps = { orders: { state: "deferred", why: "remote" } };
  assert.deepEqual(offers(), ["head", "all"]);
  flow.steps = { table: { state: "deferred", why: "large_table" } };
  assert.deepEqual(offers(), ["all"]);
  flow.steps = { orders: { state: "deferred", why: "nothing_new" } };
  assert.deepEqual(offers(), []);
  Object.assign(flow, { scope: "head", steps: { orders: ok({ whole: false }) } });
  assert.deepEqual(offers(), ["all"]);
  flow.read = "all";
  assert.deepEqual(offers(), []);
});

test("what fails comes before what to look at, and nothing is said without a reason", () => {
  graph();
  flow.steps = { orders: ok(), paid: ok(), named: ok({ account: { unmatched_left: 2 }, views: { rows: 9, unmatched_left: 2 } }), check: ok({ checks: [{ ok: true }] }), table: ok() };
  assert.deepEqual(alerts().map((a) => [a.tone, a.step, a.view]), [["caution", "named", "unmatched_left"]]);
  flow.steps.check = { state: "error", error: "Duplicate key: id", views: { rows: 9, failed: 2 } };
  flow.steps.table = { state: "blocked", by: "check" };
  assert.deepEqual(alerts().map((a) => a.step), ["check", "named"]);
  assert.equal(stepMark(state.N.table, flow.steps.table)!.tone, "bad");
  flow.steps.named = ok({ whole: false, unmatched: 3, views: { unmatched_left: null } });
  assert.match(alerts()[1].text, /1,000/);
  flow.steps = { orders: ok(), paid: ok(), named: ok(), check: ok(), table: ok() };
  assert.deepEqual(alerts(), []);
  // It takes no part in the table.
  state.N.loose = step("filt", "x > 1");
  state.E.push(["orders", "loose"] as any);
  flow.steps.loose = ok();
  assert.deepEqual(alerts().map((a) => a.step), ["loose"]);
});

test("what a step does", () => {
  graph();
  assert.equal(describe("orders"), "orders.csv");
  assert.equal(describe("paid"), "Keeps the rows where status = 'paid'.");
  assert.equal(describe("named"), "Adds the rows of “file” with the same id.");
  assert.equal(describe("check"), "No duplicates id · Minimum row count 1");
  flow.steps.table = ok({ current: 42, after: 45 });
  assert.match(describe("table"), /42 rows now, 45 rows after the load\.$/);
  say(ko);
  assert.match(describe("table"), /지금 42행, 적재 후 45행이에요\.$/);
  assert.equal(describe("paid"), "status = 'paid' 조건에 맞는 행만 남겨요.");
  say(en);
});
