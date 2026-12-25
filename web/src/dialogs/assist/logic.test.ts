import assert from "node:assert/strict";
import { test } from "node:test";
import { cellText, height, inserted, matching, pinned, shownColumns } from "./logic.ts";

test("the pinned column stays first", () => {
  assert.equal(pinned(["a", "id"], "a"), "a");
  assert.equal(pinned(["a", "id"], undefined), "id");
  assert.equal(pinned(["a", "b"], "z"), "a");
  assert.deepEqual(shownColumns(["a", "id", "b"], "id", "B"), ["id", "b"]);
  assert.deepEqual(shownColumns([], undefined, ""), []);
});
test("cells, heights and names", () => {
  assert.equal(cellText(null), "NULL");
  assert.equal(cellText({ a: 1 }), '{"a":1}');
  assert.equal(height(200), 85);
  assert.equal(height(1), 20);
  assert.equal(inserted('a"b', true), '"a""b"');
  assert.equal(matching([{ name: "Ab" }], "a").length, 1);
});
