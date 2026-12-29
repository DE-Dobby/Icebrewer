import { test } from "node:test";
import assert from "node:assert/strict";
import { since, size, worth } from "./model.ts";
import { leading, signed } from "./model.ts";

test("a size has one decimal only below ten", () => {
  assert.equal(size(299_000_000, "en"), "299 MB");
  assert.equal(size(1_800_000_000, "en"), "1.8 GB");
  assert.equal(size(4_000_000, "en"), "4 MB");
  assert.equal(size(999_700, "en"), "1 MB");
  assert.equal(size(0, "en"), "0 B");
  assert.equal(size(null, "en"), "–");
});

test("how long ago is said in days, weeks and months", () => {
  const now = new Date(2026, 11, 25, 12);
  const ago = (days: number) => since(new Date(2026, 11, 25 - days, 1), "en", now);
  assert.equal(ago(0), "Today");
  assert.equal(ago(1), "Yesterday");
  assert.equal(ago(5), "5 days ago");
  assert.equal(ago(21), "3 weeks ago");
  assert.equal(ago(90), "3 months ago");
});

test("an action which is refused or has nothing to do is not offered", () => {
  assert.equal(worth({ count: 3 }), true);
  assert.equal(worth({ count: 0 }), false);
  assert.equal(worth({ refused: { key: "careShared", values: {} } }), false);
});

test("only the steps which lead to the table are drawn", () => {
  const flow = [
    { key: "a", inputs: [] as string[] }, { key: "b", inputs: [] as string[] },
    { key: "f", inputs: ["a"] }, { key: "t", inputs: ["f"], table: "s.t" }, { key: "u", inputs: ["b"], table: "s.u" },
  ];
  assert.deepEqual(leading(flow, "s.t").map(s => s.key), ["a", "f", "t"]);
  assert.equal(signed(-4, "4"), "−4");
  assert.equal(signed(0, "0"), "0");
});
