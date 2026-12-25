import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "../../core/i18n.ts";
import * as L from "./logic.ts";
import type { Step } from "../../core/types.ts";

const sentences = JSON.parse(readFileSync(new URL("../../../../icebrewer/en.json", import.meta.url), "utf8"));
useStrings({ ...sentences, ...sentences.raised });

const step = (unique: string, min: string, rules: [string, string, string][] = []): Step =>
  ({ t: "chk", c: [["", unique], ["", min]], rules: rules.map(([kind, col, arg]) => ({ kind, col, arg })) }) as unknown as Step;

test("a not_null row with several columns is one line for each", () => {
  const found = L.lines(step("", "", [["not_null", "a, b", ""], ["not_null", "", ""]]));
  assert.deepEqual(found.map((l) => l.id), ["not_null:0:0", "not_null:0:1", "not_null:1"]);
});

test("removing one column keeps the others of its row", () => {
  const n = step("", "", [["not_null", 'a, "b,c"', ""]]);
  L.removeLine(n, L.lines(n)[0]);
  assert.equal(n.rules[0].col, '"b,c"');
});

test("bounds keep an empty side and typed separators", () => {
  assert.deepEqual(L.bounds("null, 5"), ["", "5"]);
  assert.equal(L.writeBounds([L.bound("1,000"), ""]), "1000, null");
  assert.equal(L.bound("a,b"), '"a,b"');
  assert.equal(L.shown("1,000", "1000", L.bound), "1,000");
});

test("unfinished rows are left out of what the engine reads", () => {
  const rules = step("", "", [["values", "a", ""], ["range", "b", "1, 2"], ["exists_in", "c", "x.y.z"], ["not_null", "", ""]]).rules;
  assert.deepEqual(L.finished(rules).map((r) => r.kind), ["range", "exists_in"]);
});

test("a suggestion which a line says already is not offered", () => {
  const said = L.lines(step("id", "", [["not_null", "a", ""]]));
  const left = L.unsaid([{ kind: "unique", column: "x" }, { kind: "not_null", column: "a" }, { kind: "not_null", column: "b" }], said);
  assert.deepEqual(left.map((s) => s.column), ["b"]);
});
