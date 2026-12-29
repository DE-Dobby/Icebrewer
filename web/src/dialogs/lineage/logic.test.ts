import assert from "node:assert/strict";
import { test } from "node:test";
import { firstColumn, reference, stamps, type Lineage } from "./logic.ts";

const data = {
  labels: { a: { title: "A", source: "file.csv" }, b: { title: "B", job: "j" } },
  recorded: { a: "t", b: "t" },
} as unknown as Lineage;

test("references are named as on the canvas", () => {
  const names = (step: string) => (step === "a" ? "Orders" : undefined);
  assert.equal(reference(data, names, "a.x.y"), "Orders.x.y");
  assert.equal(reference(data, names, "a.x", " of "), "file.csv of x");
  assert.equal(reference(data, names, "b.x"), "j / B.x");
});
test("the column shown first and each time once", () => {
  assert.equal(firstColumn("x", { x: 1 }), "x");
  assert.equal(firstColumn(undefined, { "*": 1 }), "*");
  assert.equal(firstColumn("z", {}), "");
  assert.deepEqual(stamps(data, { path: ["a", "b", "c"] } as never), [["t", ["a", "b"]]]);
});
