import assert from "node:assert/strict";
import { test } from "node:test";
import { accept, columnCode, indent, inString, numberFrom, parameterName, shift, shown, template, wantsList, withParameter } from "./logic.ts";

test("numbers of settings", () => {
  assert.equal(numberFrom(" 12 ", true), 12);
  assert.equal(numberFrom("1.5", true), undefined);
  assert.equal(numberFrom("1.5", false), 1.5);
  assert.equal(numberFrom("", false), undefined);
  assert.deepEqual(numberFrom("9007199254740993", true), { number: "9007199254740993" });
  assert.equal(shown({ number: ".nan" }), ".nan");
  assert.equal(shown(false), "false");
});

test("strings and column names", () => {
  assert.equal(inString('df["me'), true);
  assert.equal(inString('df["memo"] + x'), false);
  assert.equal(inString('# it"s'), false);
  assert.equal(columnCode("df[", 'say "hi"'), '"say \\"hi\\""');
  assert.equal(columnCode('df["', "메모"), "메모");
});

test("when the list is asked for", () => {
  for (const yes of ["df.", "x = pri", 'df["', 't["메']) assert.ok(wantsList(yes), yes);
  for (const no of ["", "x = ", "x = 1.", "x = 12", "# df.", "f("]) assert.ok(!wantsList(no), no);
});

test("accepting an item", () => {
  assert.deepEqual(accept("x.fil", 5, 3, { name: "filter", kind: "function" }), { start: 2, end: 5, insert: "filter()", back: 1 });
  assert.equal(accept("x.fil(", 5, 3, { name: "filter", kind: "function" }).insert, "filter");
  assert.equal(accept("from a import fi", 16, 2, { name: "find", kind: "function" }).insert, "find");
  assert.equal(accept('t["me', 5, 2, { name: "memo", kind: "column" }).insert, "memo");
});

test("indenting", () => {
  assert.equal(indent("def run(t):"), "    ");
  assert.equal(indent("    if x:  # y"), "        ");
  assert.equal(indent("    y = 1"), "    ");
  const text = "a\nb\n\nc";
  assert.deepEqual(shift(text, 0, 4, false), { from: 0, to: 3, insert: "    a\n    b", start: 4, end: 12 });
  assert.equal(shift("    a\n  b", 0, 9, true).insert, "a\nb");
});

test("the first code of a step", () => {
  assert.equal(template(["orders", "환불", "in"]), "def run(orders, table2, table3):\n    return orders\n");
  assert.equal(template([]), "def run(table):\n    return table\n");
});

test("another table becomes a parameter of run", () => {
  assert.equal(parameterName("big orders", []), "big_orders");
  assert.equal(parameterName("2024", ["t_2024"]), "t_2024_2");
  assert.equal(parameterName("class", []), "t_class");
  const put = (source: string, inputs: string[]) => {
    const fix = withParameter(source, inputs, "people");
    return fix && source.slice(0, fix.start) + fix.text + source.slice(fix.end);
  };
  assert.equal(put("def run(orders, limit: int = 2):\n", ["orders"]), "def run(orders, people, limit: int = 2):\n");
  assert.equal(put("def run(orders: pd.DataFrame):\n", ["orders"]), "def run(orders: pd.DataFrame, people: pd.DataFrame):\n");
  assert.equal(put("def run(\n    orders,\n    limit=2,\n):\n", ["orders"]), "def run(\n    orders, people,\n    limit=2,\n):\n");
  assert.equal(put("def run():\n", []), "def run(people):\n");
  assert.equal(put("x = 1\n", ["orders"]), undefined);
});
