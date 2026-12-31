import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { before, test } from "node:test";
import { useStrings } from "../core/i18n.ts";
import { ago, changeText, cutSaid, holds, models, needsAttention, order, progress, section } from "./model.ts";

before(() => {
  useStrings(JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8")));
});

const files = { files: [], fileInfo: {}, total: 0 };

test("runs come first, then failures newest first, then names", () => {
  const row = (id: string, status?: string, started = "2026-01-01T00:00:00Z") => ({
    id,
    name: id,
    last: status ? { run_id: id, status: status as "success", started } : null,
  });
  const rows = models(
    [row("b"), row("a10"), row("a2"), row("old", "failed"), row("new", "partial", "2026-02-01T00:00:00Z"), row("run", "running")],
    files,
  );
  assert.deepEqual(rows.sort(order).map(m => m.id), ["run", "new", "old", "a2", "a10", "b"]);
});

test("the line puts its jobs in order and shows those of other projects", () => {
  const entry = (id: string, job: string | null, place?: number) => ({ id, job, name: job ?? "other (shop)", scheduled: false, place });
  const line = { jobs: 1, room: null, running: [entry("1", null)], waiting: [entry("2", "b", 1), entry("3", "a", 2), entry("4", "b", 3)] };
  const rows = models([{ id: "a", name: "a" }, { id: "b", name: "b" }, { id: "c", name: "c" }], files, line).sort(order);
  assert.deepEqual(rows.map(m => [m.key, section(m)]), [
    ["line:1", "running"], ["b", "waiting"], ["a", "waiting"], ["line:4", "waiting"], ["c", "rest"],
  ]);
});

test("a job says at once that it starts or waits", () => {
  const state = (running: number) => {
    const others = Array.from({ length: running }, (_, i) => ({ id: "r" + i, job: null, name: "r", scheduled: false }));
    const line = { jobs: 2, room: null, running: others, waiting: [] };
    return models([{ id: "a", name: "a" }], files, line, new Set(["a"])).find(m => m.key === "a")!.state;
  };
  assert.deepEqual([state(0), state(1), state(2)], ["running", "running", "waiting"]);
});

test("a project file of a registered job is not listed twice", () => {
  const info = { id: "a", job: "a", file: "a.yaml" };
  const listing = { files: ["a.yaml", "b.yaml"], fileInfo: { "a.yaml": info, "b.yaml": { ...info, job: "b" } }, total: 2 };
  assert.deepEqual(
    models([{ id: "a", name: "a" }], listing).map(m => [m.key, m.kind]),
    [["a", "job"], ["b", "file"]],
  );
});

test("words of a row", () => {
  assert.equal(changeText({ table: "t" }), "");
  assert.equal(changeText({ table: "t", added: 1, deleted: 0 }), "1 row added");
  const now = new Date(2026, 4, 2, 12);
  assert.equal(ago(new Date(2026, 4, 2, 11, 59, 30), false, now), "Just now");
  assert.equal(ago(new Date(2026, 4, 2, 11, 59, 30), true, now), "just now");
  assert.equal(progress({ run_id: "r", status: "running", started: "", current: "a", completed: 1, total: 2 }), "Now: a · 1 of 2 steps done");
  assert.equal(holds(models([{ id: "a", name: "Orders" }], files)[0], "ord"), true);
});

test("a replace from a value on says what came again and what is new", () => {
  const target = { table: "btc.blocks", added: 12, deleted: 3, replaced: { again: 3, new: 9, removed: 3 } };
  assert.equal(changeText(target), "Put in again 3 · New 9");
  assert.equal(changeText({ ...target, replaced: { again: 0, new: 9, removed: 0 } }), "9 rows added");
});

test("what the history alone does not say", () => {
  const at = "2026-05-02T00:00:00Z";
  const run = (status: "success" | "failed" | "held" | "interrupted", stopped?: boolean) => ({ run_id: "r", status, started: at, stopped });
  const jobs = [
    { id: "held", name: "held", last: run("held") },
    { id: "hand", name: "hand", last: run("interrupted", true) },
    { id: "never", name: "never", last: run("success") },
    { id: "halted", name: "halted", last: run("success") },
    { id: "late", name: "late", last: run("success") },
  ];
  const plan = {
    entries: [{ overdue: { due: at, reason: "off" as const, jobs: ["late"] } }],
    paused: { halted: { code: "scheduleFailed" }, hand: { code: "schedulePausedByYou" } },
  };
  const cut = { run_id: "n", started: at, job: "held", total: 5, ok: 1, left: 1, failed: 0, stopped: 0, apart: 0, never: { never: at } };
  const got = Object.fromEntries(models(jobs, files, undefined, undefined, { cut, plan: plan as never }).map(m => [m.id, m]));
  assert.deepEqual(
    jobs.map(j => got[j.id].state),
    ["held", "stopped", "left", "halted", "overdue"],
  );
  assert.equal(got.never.good, at);
  assert.deepEqual(jobs.filter(j => needsAttention(got[j.id].state)).map(j => j.id), ["held", "never", "halted", "late"]);
});

test("the counts of a run of all which was cut add up to its total", () => {
  const n = [0, 1, 2];
  for (const ok of n) for (const failed of n) for (const stopped of n) for (const rest of n) for (const apart of n) {
    const total = ok + failed + stopped + rest + apart;
    const said = cutSaid({ total, ok, failed, stopped, apart, left: failed + stopped + rest });
    // The first part names the total and the successes; each other part counts some of the rest.
    const numbers = said.split(" · ").map((part) => (part.match(/\d+/g) ?? []).map(Number));
    assert.equal(numbers[0].reduce((a, b) => Math.max(a, b)), total);
    assert.equal(ok + numbers.slice(1).reduce((sum, [count]) => sum + count, 0), total, said);
  }
});
