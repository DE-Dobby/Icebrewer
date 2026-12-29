import assert from "node:assert/strict";
import { test } from "node:test";
import { explain, type Failed, type Fix } from "./explain.ts";

const tables = [{ name: "orders", columns: ["id", "memo"] }];
const said = (what: string) => `Python error in code/x.py line 3: ${what}. Inputs: orders (3 rows, 2 columns)`;
const put = (source: string, fix: Fix) => source.slice(0, fix.start) + fix.text + source.slice(fix.end);
const fails = (error: string, more: Partial<Failed> = {}): Failed => ({ error, line: 3, type: "X", ...more });

test("a column which is not there offers the nearest name", () => {
  const source = 'def run(orders):\n    x = 1\n    return orders.select(["id", "mem"])\n';
  const got = explain(fails(said(`KeyError: 'Field "mem" does not exist in schema'`), { missing_column: "mem" }), source, tables);
  assert.equal(got.kind, "column");
  assert.ok(got.kind === "column" && got.near === "memo");
  assert.equal(put(source, got.kind === "column" ? got.fix! : null!), source.replace('"mem"', '"memo"'));
  const dropped = explain(fails(said(`KeyError: "Column 'zzz' not found"`), { missing_column: "zzz" }), source, tables);
  assert.ok(dropped.kind === "column" && dropped.near === null && !dropped.fix);
  // A key of something else is no column.
  assert.equal(explain(fails(said("KeyError: 'mem'")), source, tables).kind, "plain");
});

test("an empty value in text work, and where it came from", () => {
  const loop = 'def run(orders):\n    for t in orders["memo"].to_pylist():\n        t.strip()\n';
  const strip = fails(said("AttributeError: 'NoneType' object has no attribute 'strip'"), { locals: { t: "None" } });
  const got = explain(strip, loop, tables);
  assert.ok(got.kind === "empty" && got.variable === "t" && got.column === "memo" && got.table === "orders");
  assert.equal(got.kind === "empty" && put(loop, got.fix!), loop.replace("t.strip", '(t or "").strip'));

  const listed = 'def run(orders):\n    x = 1\n    out = [t.strip() for t in orders["memo"].to_pylist()]\n';
  const inList = explain({ ...strip, locals: {} }, listed, tables);
  assert.ok(inList.kind === "empty" && inList.column === "memo" && inList.fix!.shown === 'out = [(t or "").strip() for t in orders["memo"].to_pylist()]');

  const rows = 'def run(orders):\n    for row in orders.to_pylist():\n        n = len(row["memo"])\n';
  const length = explain(fails(said("TypeError: object of type 'NoneType' has no len()")), rows, tables);
  assert.ok(length.kind === "empty" && length.column === "memo" && length.fix!.shown === 'n = len((row["memo"] or ""))');

  const joined = 'def run(orders):\n    a = None\n    b = "x" + a\n';
  const added = explain(fails(said('TypeError: can only concatenate str (not "NoneType") to str'), { locals: { a: "None" } }), joined, tables);
  assert.ok(added.kind === "empty" && !added.column && added.fix!.shown === 'b = "x" + (a or "")');
});

test("nothing is guessed where the values do not prove it", () => {
  const two = 'def run(orders):\n    for row in orders.to_pylist():\n        row["id"].strip() + row["memo"].strip()\n';
  const got = explain(fails(said("AttributeError: 'NoneType' object has no attribute 'strip'")), two, tables);
  assert.ok(got.kind === "empty" && !got.variable && !got.column && !got.fix);
  // The sentence around Python's words may be translated: the traceback is not.
  const translated = fails("2번째 줄에서 Python 오류", { type: "AttributeError", output: "Traceback:\nAttributeError: 'NoneType' object has no attribute 'strip'\n" });
  assert.equal(explain(translated, two, tables).kind, "empty");
  // .year is no text work.
  assert.equal(explain(fails(said("AttributeError: 'NoneType' object has no attribute 'year'")), two, tables).kind, "plain");
  assert.equal(explain(fails(said("ZeroDivisionError: division by zero")), two, tables).kind, "plain");
});

test("a missing package, and a run which gives no table", () => {
  assert.deepEqual(explain(fails("needs the package zz", { missing: "zz" }), "", tables), { kind: "package", name: "zz" });
  const none = { error: "code/x.py: The function must return one table, not NoneType" };
  const source = "def run(orders, n: int = 1):\n    orders.num_rows\n\n\ndef other():\n    return 1\n";
  const got = explain(none, source, tables);
  assert.ok(got.kind === "nothing");
  assert.equal(got.kind === "nothing" && put(source, got.fix!), source.replace("num_rows\n", "num_rows\n    return orders\n"));
  const some = explain(none, "def run(orders):\n    if 1:\n        return orders\n", tables);
  assert.ok(some.kind === "nothing" && !some.fix);
  assert.equal(explain({ error: "code/x.py: The function must return one table, not int" }, source, tables).kind, "plain");
});
