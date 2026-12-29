import assert from "node:assert/strict";
import { test } from "node:test";
import { useStrings } from "../core/i18n.ts";
import en from "../../../icebrewer/en.json" with { type: "json" };
import { dayKey, dayOf, happened, notReached, stepRows, weekOf, type Run } from "./model.ts";

useStrings(en as unknown as Record<string, string>);

test("weeks end with today and go back from it", () => {
  const today = new Date(2026, 11, 28, 15);
  const now = weekOf(today, today);
  assert.equal(now.at, 6);
  assert.equal(dayKey(now.days[0]), "2026-12-22");
  assert.equal(now.edges.length, 8);
  const before = weekOf(dayOf("2026-12-21")!, today);
  assert.equal(before.at, 6);
  assert.equal(dayKey(before.days[0]), "2026-12-15");
  assert.equal(weekOf(dayOf("2026-12-22")!, today).at, 0);
  // A day which has not come is today.
  assert.equal(weekOf(dayOf("2027-01-05")!, today).at, 6);
  assert.equal(dayOf("2026-02-30"), null);
});

const run = (more: Partial<Run>): Run => ({
  job: "a", name: "a", run_id: "1", started: "", status: "success", tables: [], tables_loaded: 0, tables_total: 0, ...more,
});

test("a line says why a run stopped, or what it loaded", () => {
  assert.equal(happened(run({ status: "failed", reason: "No file" })), "No file");
  assert.equal(happened(run({ tables: [{ table: "a.b", committed: 4, outcome: "unchanged" }] })), "No new rows, so nothing changed");
  assert.equal(happened(run({ tables: [{ table: "a.b", committed: 9, added: 5, updated: 0, deleted: 0 }] })), "a.b · 5 rows added");
});

test("the rows of a step and how far a run got", () => {
  assert.equal(stepRows({ rows: 3, account: { output: 2 } }), 2);
  assert.equal(stepRows({ rows: 3, lineage: [1], account: { output: 2 } }), 3);
  assert.ok(notReached({ status: "skipped" }));
  assert.ok(!notReached({ status: "skipped", outcome: "already_loaded" }));
});
