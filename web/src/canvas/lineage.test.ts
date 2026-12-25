import test from "node:test";
import assert from "node:assert/strict";
import { cardMark, edgeMark, markClasses } from "./lineage.ts";

const info = { path: ["a", "b", "c"], value_path: ["a", "c"], value_edges: [["a", "c"]] as [string, string][] };

test("value, influence and the rest", () => {
  assert.equal(markClasses(cardMark(info, "a")), " traced");
  assert.equal(markClasses(cardMark(info, "b")), " influences");
  assert.equal(markClasses(cardMark(info, "d")), " faded");
  assert.equal(cardMark(info, "b").role, "influence");
  assert.equal(markClasses(cardMark(null, "a")), "");
  assert.equal(markClasses(edgeMark(info, "a", "c")), " traced");
  assert.equal(markClasses(edgeMark(info, "a", "b")), " influences");
  assert.equal(markClasses(edgeMark(info, "c", "d")), " faded");
});
