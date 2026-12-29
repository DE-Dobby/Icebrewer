import assert from "node:assert/strict";
import { test } from "node:test";
import { contextAt, find, ident, lineSpan, near, suggest, type Words } from "./logic.ts";

const say: Words = {
  bare: (n) => /^[a-z_][a-z0-9_]*$/.test(n),
  quoted: (n) => `"${n.replaceAll('"', '""')}"`,
  typeName: (t) => t,
  inputNote: "input",
  functionNote: "function",
};
const sources = () => [{ step: "orders", title: "Orders", columns: [{ name: "amount", type: "int" }, { name: "Order Date", type: "date" }] }];
const labels = (sql: string, forced = false) => suggest(sql, sql.length, forced, sources, say)?.items.map((i) => i.label) ?? null;

test("nothing inside texts and comments", () => {
  for (const sql of ["select 'am", "-- am", "/* am"]) assert.equal(contextAt(sql, sql.length), null);
  assert.equal(contextAt('select "Or', 10)!.quoted, true);
});
test("columns come before functions and inputs", () => {
  assert.equal(labels("select a")![0], "amount");
  assert.ok(labels("select a")!.includes("avg"));
  assert.equal(labels("select orders.")!.length, 2);
  assert.equal(labels("select amount"), null);
  assert.equal(labels("select"), null);
  assert.equal(labels("select 1"), null);
  assert.deepEqual(labels("select ", true), ["amount", "Order Date"]);
});
test("names which cannot stand bare are quoted", () => {
  assert.equal(ident(say, "order"), '"order"');
  assert.equal(ident(say, "amount"), "amount");
});
test("the unknown name is found and a near one offered", () => {
  assert.equal(near("amonut", ["amount", "id"]), "amount");
  assert.equal(near("zzz", ["amount"]), null);
  assert.deepEqual(find("select x,\n amonut from a", "amonut", 2), { start: 11, end: 17, line: 2 });
  assert.equal(find("select 'amonut'", "amonut"), undefined);
  assert.deepEqual(lineSpan("a\nbb", 2), { start: 2, end: 4 });
  assert.equal(lineSpan("a", 3), undefined);
});
test("after FROM and JOIN the inputs are offered, and a known name is left as typed", () => {
  const two = () => [...sources(), { step: "product", title: "Product", columns: [{ name: "product_id", type: "int" }] }];
  const said = (sql: string, forced = false) => suggest(sql, sql.length, forced, two, say)?.items.map((i) => i.label) ?? null;
  assert.equal(said("select * from product"), null);
  assert.deepEqual(said("select * from pro"), ["product"]);
  assert.deepEqual(said("select * from orders join ", true), ["orders", "product"]);
  assert.deepEqual(said("select * from orders o, pro"), ["product"]);
  assert.equal(said("select product"), null);
  assert.deepEqual(said("select product_i"), ["product_id"]);
  assert.equal(said("select 1 as prod"), null);
  for (const value of ["select extract(year from produ", "select a is distinct from produ"]) assert.ok(said(value)!.includes("product_id"), value);
});
