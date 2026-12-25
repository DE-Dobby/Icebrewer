import assert from "node:assert/strict";
import { test } from "node:test";
import { joins, nested, renamed, suggest, unionColumns, wider } from "./model.ts";

test("union types widen as the engine does", () => {
  assert.equal(wider("int32", "uint32"), "int64");
  assert.equal(wider("int64", "double"), "double");
  assert.equal(wider("int64", "double", false), null);
  assert.equal(wider("timestamp[s, tz=Asia/Seoul]", "timestamp[us, tz=UTC]"), "timestamp[us, tz=UTC]");
  assert.equal(wider("timestamp[s]", "timestamp[s, tz=UTC]"), null);
  assert.equal(wider("list<item: int32>", "large_list<item: int64>"), "list<item: int64>");
  assert.deepEqual(nested("struct<a: int32, b: list<item: int8>>")!.fields, [["a", "int32"], ["b", "list<item: int8>"]]);
});

test("join keys", () => {
  assert.equal(joins("string", "large_string"), true);
  assert.equal(joins("int64", "string"), false);
  assert.equal(joins("list<item: int32>", "list<item: int32>"), false);
});

test("the suggested key prefers a name ending like one", () => {
  const columns = ["name", "id", "customer_id"].map((name) => ({ name, type: "int64" }));
  assert.equal(suggest(columns, columns), "customer_id");
  assert.equal(suggest([{ name: "a", type: "int64" }], []), undefined);
});

test("columns across inputs, differences first", () => {
  const rows = unionColumns([
    [{ name: "same", type: "int64" }, { name: "bad", type: "int64" }, { name: "one", type: "int64" }],
    [{ name: "same", type: "int64" }, { name: "bad", type: "string" }],
  ]);
  assert.deepEqual(rows.map((r) => [r.name, r.rank, r.bad]), [["bad", 0, 1], ["one", 1, -1], ["same", 3, -1]]);
});

test("a taken column with a name of the first input gets another", () => {
  const left = [{ name: "v", type: "int64" }, { name: "r_v", type: "int64" }];
  assert.deepEqual(renamed(["v"], left, left, "r"), { v: "r_v_2" });
});
