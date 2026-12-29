import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { before, test } from "node:test";
import { useStrings } from "../core/i18n.ts";
import { ago, changeText, holds, models, order, progress, section } from "./model.ts";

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
