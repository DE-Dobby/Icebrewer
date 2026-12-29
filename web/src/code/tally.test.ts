import assert from "node:assert/strict";
import { test } from "node:test";
import { tally } from "./tally.ts";

test("the most frequent values, the empty one too", () => {
  assert.deepEqual(tally(["b", "a", "a", null, undefined]), { values: [["a", 2], [null, 2], ["b", 1]], other: 0 });
  assert.equal(tally(["a", "a", "b", "c", "d", "e", "f", "g"]).other, 2);
});
