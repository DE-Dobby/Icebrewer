import assert from "node:assert/strict";
import { test } from "node:test";
import { addSource, byTable, calculation, cardColumns, choiceQueue, columnsFirst, dropSource, keptSteps, stopping, stopReason, turns } from "./model.ts";

const tick = () => new Promise((next) => setTimeout(next, 5));

test("an answer of an older turn is not taken", () => {
  const turn = turns(), first = turn.next(), second = turn.next();
  assert.equal(turn.is(first), false);
  assert.equal(turn.is(second), true);
});

test("choices are sent one after another, only the last of a question", async () => {
  const sent: string[] = [], release: (() => void)[] = [];
  const queue = choiceQueue((id, value) => new Promise((done) => { sent.push(id + "=" + value); release.push(done); }), () => {});
  queue.add("filter", "a");
  queue.add("filter", "b");
  queue.add("mode", "x");
  queue.add("filter", "c");
  assert.deepEqual(sent, ["filter=a"]);
  assert.equal(queue.pending("filter"), "c");
  assert.equal(queue.busy(), true);
  for (let i = 0; i < 3; i++) { release[i]?.(); await tick(); }
  assert.deepEqual(sent, ["filter=a", "filter=c", "mode=x"]);
  assert.equal(queue.busy(), false);
});

test("what stops a run, and the columns question first", () => {
  const draft = { nodes: { a: { state: "ok" }, publish: { state: "error" } }, targets: [{ key: "publish", error: "missing column" }] } as any;
  assert.deepEqual(stopping(draft), ["publish"]);
  assert.equal(stopReason(draft), "missing column");
  assert.deepEqual(columnsFirst([{ id: "mode:p" }, { id: "columns:p" }]).map((q) => q.id), ["columns:p", "mode:p"]);
});

test("the steps which a draft keeps are the page's own", () => {
  const before = { a: { build: 1 }, b: { n: "old" } }, after = { a: {}, b: { n: "new" }, c: {} };
  const out = keptSteps<any>(before, after, { changes: { added: ["c"], changed: ["b"], removed: [], settings: {} } });
  assert.equal(out.a, before.a);
  assert.equal(out.b, after.b);
  assert.equal(out.c, after.c);
});

test("sources are listed once, and a card shows a group and a number", () => {
  const file = { kind: "file" as const, path: "a.csv" };
  assert.equal(addSource(addSource([], file), { ...file }).length, 1);
  assert.equal(dropSource([file], { ...file }).length, 0);
  assert.equal(cardColumns([{ name: "d", type: "date32[day]" }, { name: "n", type: "int64" }]).value, 1);
  // A number which names a row is no measure: it gets no bar.
  const named = [{ name: "d", type: "string" }, { name: "order_id", type: "int64" }, { name: "amount", type: "int64" }];
  assert.deepEqual(cardColumns(named), { groups: [0], value: 2, bar: true });
  assert.deepEqual(cardColumns(named.slice(0, 2)), { groups: [0], value: 1, bar: false });
  // Two columns which name the groups both stand, so that no row looks repeated.
  const two = [{ name: "day", type: "date32[day]" }, { name: "branch", type: "string" }, { name: "visits", type: "int64" }];
  assert.deepEqual(cardColumns(two, ["day", "branch"]), { groups: [0, 1], value: 2, bar: true });
});

test("a draft without numbers is not said to be calculated", () => {
  assert.equal(calculation({ nodes: { a: { state: "ok", rows: 3 } } }), "all");
  assert.equal(calculation({ nodes: { a: { state: "ok", rows: 3 }, b: { state: "not_calculated" } } }), "partly");
  assert.equal(calculation({ nodes: { a: { state: "not_calculated" } } }), "no");
});

test("one can wait for what was chosen to be calculated", async () => {
  let release = () => {}, over = false;
  const queue = choiceQueue(() => new Promise((done) => { release = done; }), () => {});
  queue.add("name", "x");
  void queue.idle().then(() => { over = true; });
  await tick();
  assert.equal(over, false);
  release();
  await tick();
  assert.equal(over, true);
});

test("the questions of one table stand together", () => {
  const ids = ["mode:publish", "keep:paid", "table:publish", "mode:publish_2"].map((id) => ({ id }));
  assert.deepEqual(byTable(ids).map((g) => g.map((q) => q.id)),
    [["mode:publish", "table:publish"], ["keep:paid"], ["mode:publish_2"]]);
});
