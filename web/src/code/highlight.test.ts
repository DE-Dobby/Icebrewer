import assert from "node:assert/strict";
import { test } from "node:test";
import { opens, paintLine } from "./highlight.ts";

const kinds = (line: string, language: "sql" | "python", open = "") =>
  paintLine(line, language, open).parts.filter(([kind]) => kind).map(([kind, text]) => kind + ":" + text);

test("parts of a line are its whole text", () => {
  for (const [line, language] of [
    ["SELECT sum(\"금액\") AS total, 'it''s' -- 합계", "sql"],
    ["x = f'{a}' + \"b\\\"c\" + rb'\\n'  # 주석", "python"],
  ] as const)
    assert.equal(paintLine(line, language, "").parts.map((p) => p[1]).join(""), line);
});

test("words, calls, text, numbers and comments", () => {
  assert.deepEqual(kinds("SELECT sum(amount), 'from' FROM t WHERE a > 1.5 -- x", "sql"),
    ["key:SELECT", "call:sum", "text:'from'", "key:FROM", "key:WHERE", "number:1.5", "comment:-- x"]);
  assert.deepEqual(kinds('def run(t, other="기타"):  # 설명', "python"), ["key:def", "call:run", 'text:"기타"', "comment:# 설명"]);
});

test("what goes on over lines", () => {
  assert.deepEqual(opens(["a /* x", "y", "*/ 'b", "c' d"], "sql"), ["", "/*", "/*", "'"]);
  assert.deepEqual(opens(['x = """', "def not_code", '"""', "y = 1"], "python"), ["", '"""', '"""', ""]);
  assert.deepEqual(kinds('""" end', "python", '"""'), ['text:"""']);
  // A comment's quote opens nothing.
  assert.deepEqual(opens(["-- it's", "select 1"], "sql"), ["", ""]);
});
