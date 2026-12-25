import assert from "node:assert/strict";
import { test } from "node:test";
import * as m from "./model.ts";

test("files: documents and gone choices, chosen first", () => {
  const chosen = { "b.pdf": {}, "gone.pdf": {} };
  assert.deepEqual(m.listFiles(["a.md", "x.csv", "b.pdf"], chosen), ["b.pdf", "gone.pdf", "a.md"]);
  assert.equal(m.withChoice({ a: {} }, "a", null), undefined);
  assert.deepEqual(m.withChoice(undefined, "a", { blocks: ["1"] }), { a: { blocks: ["1"] } });
  assert.ok(m.hasSection("data/*", undefined) && m.hasSection("x.csv", { a: {} }) && !m.hasSection("x.csv", undefined));
});

test("boxes of every page and of one page", () => {
  const one = m.setBoxes(null, 1, false, [[0, 0, 1, 1], [0.1, 0.1, 0.9, 0.9]]);
  assert.deepEqual(one, { box: [0.1, 0.1, 0.9, 0.9] });
  assert.deepEqual(m.pageBoxes(one, 2, true), [[0.1, 0.1, 0.9, 0.9]]);
  const own = m.setBoxes(one, 2, true, []);
  assert.deepEqual(own, { box: [0.1, 0.1, 0.9, 0.9], pages: { 2: [] } });
  assert.deepEqual(m.pageBoxes(own, 2, true), []);
  assert.deepEqual(m.followEvery(own!, 2), { box: [0.1, 0.1, 0.9, 0.9] });
  assert.equal(m.setBoxes({ pages: { 2: [[0, 0, 1, 1]] } }, 2, true, []), null);
});

test("keys move and resize inside the page", () => {
  assert.deepEqual(m.keyBox([0, 0, 0.5, 0.5], "ArrowLeft", false, false), [0, 0, 0.5, 0.5]);
  assert.deepEqual(m.keyBox([0, 0, 0.5, 0.5], "ArrowRight", false, true), [0.002, 0, 0.502, 0.5]);
  assert.deepEqual(m.keyBox([0, 0, 0.01, 0.5], "ArrowLeft", true, false), [0, 0, 0.01, 0.5]);
  assert.equal(m.keyBox([0, 0, 1, 1], "a", false, false), null);
});

test("drawing, moving and pulling a corner", () => {
  assert.deepEqual(m.dragBox(null, undefined, 0.8, 0.8, 0.2, 0.1), [0.2, 0.1, 0.8, 0.8]);
  assert.equal(m.dragBox(null, undefined, 0.5, 0.5, 0.505, 0.9), null);
  assert.deepEqual(m.dragBox([0.1, 0.1, 0.4, 0.4], undefined, 0, 0, 1, 1), [0.7, 0.7, 1, 1]);
  assert.deepEqual(m.dragBox([0.1, 0.1, 0.4, 0.4], "nw", 0.1, 0.1, 0.6, 0.6), [0.4, 0.4, 0.6, 0.6]);
});

test("a heading takes what stands under it", () => {
  const blocks = [["h", "heading", 1], ["p", "p", 0], ["s", "heading", 2], ["n", "heading", 1]].map(
    ([id, type, level]) => ({ id, type, level, text: "", rows: [] }) as m.Block,
  );
  assert.deepEqual(m.blockRows(blocks, new Set(["h"])).map((r) => [r.on, r.taken]), [[true, false], [true, true], [true, true], [false, false]]);
  assert.deepEqual([...m.toggleBlock(blocks, new Set(["p", "s", "n"]), blocks[0], true)].sort(), ["h", "n"]);
  assert.equal(m.blockChoice(new Set()), null);
});

test("slides and their boxes", () => {
  const slide = { id: "1", number: 1, boxes: ["a", "b", "c"].map((id) => ({ id, text: id, x: 0, y: 0, w: 1, h: 1 })) };
  assert.deepEqual(m.pressBox(slide, undefined, "b"), { without: ["a", "c"] });
  assert.deepEqual(m.pressBox(slide, { without: ["a"] }, "a"), { without: [] });
  assert.deepEqual(m.pressBox(slide, { without: [] }, "a"), { without: ["a"] });
  assert.deepEqual(m.slideChoice({ 1: { without: [] } }, { notes: false }), { slides: { 1: { without: [] } }, notes: false });
});

test("places in a text, counted in characters by the program", () => {
  const text = "😀ab cd ab";
  assert.equal(m.units(text, 2), 3);
  assert.deepEqual(m.spanOf(text, [{ path: "H", start: 1, end: 3 }], { heading: "H" }), [2, 4]);
  assert.deepEqual(m.spanOf(text, [], { text: "ab", before: "cd ", after: "" }), [8, 10]);
  assert.equal(m.spanOf(text, [], { text: "zz", before: "", after: "" }), null);
  assert.deepEqual(m.segments(text, [], [m.selectedPart(text, 5, "cd")]).map((s) => s.text), ["😀ab ", "cd", " ab"]);
});
