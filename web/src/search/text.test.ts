import assert from "node:assert/strict";
import { test } from "node:test";
import { blocks, inline, marked } from "./text.ts";

test("marks found words and joins neighbours", () => {
  assert.deepEqual(marked("Cats and cat", [["cat", true]]), [{ text: "Cats and ", mark: false }, { text: "cat", mark: true }]);
  assert.deepEqual(marked("ＡＢ", [["ab", false]]), [{ text: "ＡＢ", mark: true }]);
});

test("a path pattern keeps its stars and a link is its words", () => {
  assert.deepEqual(inline("data/**/*.csv [here](http://x) **b** [1, 2]"),
    ["data/**/*.csv here ", { strong: ["b"] }, " ", { source: "1" }, { source: "2" }]);
});

test("lists, paragraphs and code", () => {
  const found = blocks("# Head\nmore\n\n1. one\n\n2) two\n```\n<b>\n```");
  assert.deepEqual(found.map((b) => b.kind), ["p", "ol", "pre"]);
  assert.equal((found[1] as any).items.length, 2);
  assert.equal((found[2] as any).code, "<b>\n");
});
