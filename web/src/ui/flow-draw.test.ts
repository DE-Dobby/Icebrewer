import assert from "node:assert/strict";
import { test } from "node:test";
import { line, places, type Step } from "./flow-draw.ts";

const step = (key: string, inputs: string[] = [], kind = "filt"): Step => ({ key, kind, inputs });

test("a step stands right of what it reads, and tables in the last column", () => {
  const found = places([
    step("a", [], "file"), step("b", [], "file"), step("j", ["a", "b"], "join"), step("s", ["j"]),
    step("t", ["s"], "load"), step("u", ["a"], "load"),
  ]);
  assert.deepEqual([found.a, found.b], [{ column: 0, row: 0 }, { column: 0, row: 1 }]);
  assert.equal(found.j.column, 1);
  assert.equal(found.t.column, 3);
  assert.equal(found.u.column, 3);
  // Two in one column never share a row.
  assert.notEqual(found.t.row, found.u.row);
});

test("a record which lost a step or names a loop is still drawn", () => {
  assert.equal(places([step("x", ["gone"])]).x.column, 0);
  assert.ok(places([step("a", ["b"]), step("b", ["a"])]).b);
});

test("a line over a column turns in the first gap and keeps clear of the step there", () => {
  const at = places([
    { key: "a", kind: "collect", inputs: [] },
    { key: "v", kind: "chk", inputs: ["a"] },
    { key: "b", kind: "load", inputs: ["v"] },
    { key: "c", kind: "load", inputs: ["a"] },
  ]);
  // Down in the gap after "a", then level under the row of "v" and its words.
  assert.match(line(at, "a", "c", 200, 92, 25), /^M124 25C.* 276 117H476$/);
  assert.doesNotMatch(line(at, "v", "b", 200, 92, 25), /H/);
});
