import assert from "node:assert/strict";
import test from "node:test";
import { rowChange } from "./rowChange.ts";

const words = { rows: "{n} rows", columnsOne: "{n} column", columns: "{n} columns" };
const of = (rows?: number, columns?: number) => ({ rows, columns });

test("fewer rows are said, and columns where the rows are as many", () => {
  assert.equal(rowChange("filt", of(1102, 6), of(1240, 6), words), "−138");
  assert.equal(rowChange("filt", of(1102, 6), of(1240, 6), words, true), "−138 rows");
  assert.equal(rowChange("join", of(1102, 7), of(1102, 6), words), "+1 column");
  assert.equal(rowChange("cols", of(9, 2), of(9, 4), words), "−2 columns");
});

test("nothing is said of what is unknown, unchanged or not to be compared", () => {
  assert.equal(rowChange("filt", of(5), of(undefined), words), "");
  assert.equal(rowChange("filt", undefined, of(5), words), "");
  assert.equal(rowChange("sql", of(5), of(5), words), "");
  assert.equal(rowChange("dd", of(5, 3), of(5, 4), words), "");
  assert.equal(rowChange("agg", of(4), of(1102), words), "");
  assert.equal(rowChange("union", of(8), of(4), words), "");
});
