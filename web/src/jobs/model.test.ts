import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { before, test } from "node:test";
import { useStrings } from "../core/i18n.ts";
import { ago, changeText, holds, models, order, progress } from "./model.ts";

before(() => {
  useStrings(JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8")));
});

const files = { files: [], fileInfo: {}, total: 0 };

test("failures come first and newest first, then runs, then names", () => {
  const row = (id: string, status?: string, started = "2026-01-01T00:00:00Z") => ({
    id,
    name: id,
    last: status ? { run_id: id, status: status as "success", started } : null,
  });
  const rows = models(
    [row("b"), row("a10"), row("a2"), row("old", "failed"), row("new", "partial", "2026-02-01T00:00:00Z"), row("run", "running")],
    files,
  );
  assert.deepEqual(rows.sort(order).map(m => m.id), ["new", "old", "run", "a2", "a10", "b"]);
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
  assert.equal(progress({ run_id: "r", status: "running", started: "", current: "a", completed: 1, total: 2 }), "a · 1 of 2 steps done");
  assert.equal(holds(models([{ id: "a", name: "Orders" }], files)[0], "ord"), true);
});
