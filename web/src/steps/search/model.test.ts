import { test } from "node:test";
import assert from "node:assert/strict";
import { changesModel, checkedModel, tablesFed } from "./model.ts";

const step = (t: string, table = "") => ({ t, c: [["table", table]] }) as any;

test("only load steps with a table that are fed count", () => {
  const N = { e: step("embed"), s: step("sql"), a: step("load", "docs.a"), b: step("load"), c: step("load", "docs.c") };
  const E: [string, string][] = [["e", "s"], ["s", "a"], ["e", "b"]];
  assert.deepEqual(tablesFed(N, E, "e"), ["a"]);
});

test("the chosen model", () => {
  assert.equal(checkedModel("", null), "");
  assert.equal(checkedModel("fast", null), "fast");
  assert.equal(checkedModel("", {}), "accurate");
  assert.equal(checkedModel("", { model: "fast" }), "fast");
  assert.equal(changesModel("fast", "accurate"), true);
  assert.equal(changesModel("fast", "fast"), false);
  assert.equal(changesModel("", "fast"), false);
  assert.equal(changesModel("fast", undefined), false);
});
