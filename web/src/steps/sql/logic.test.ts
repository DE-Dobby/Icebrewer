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
