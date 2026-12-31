import assert from "node:assert/strict";
import test from "node:test";
import { cards, replacedRows, scale, stepTitle, together } from "./collect-model.ts";

const flow = [
  { key: "chain.blocks", kind: "collect", name: "chain.blocks", inputs: [] },
  { key: "chain.txs", kind: "collect", name: "chain.txs", inputs: [] },
  { key: "verify", kind: "chk", name: "verify", inputs: ["chain.blocks"] },
  { key: "a", kind: "load", name: "btc.blocks", inputs: ["verify"] },
  { key: "b", kind: "load", name: "btc.txs", inputs: ["chain.txs"] },
];

test("a collect step is one card, and its loads are saved together", () => {
  const found = cards(flow, { "chain.blocks": { collect: "chain", rows: 10 }, "chain.txs": { collect: "chain", rows: 21 } }, "API", "Checks");
  assert.deepEqual(found.map((s) => s.key), ["chain", "verify", "a", "b"]);
  assert.equal(found[0].rows, 31);
  assert.equal(found[0].name, "API");
  assert.equal(found[1].name, "Checks");
  assert.equal(stepTitle(flow, "verify", { code: "API", check: "Checks" }), "Checks");
  assert.equal(stepTitle(flow, "a", { code: "API", check: "Checks" }), "btc.blocks");
  assert.deepEqual(found[1].inputs, ["chain"]);
  assert.deepEqual(together(found), ["a", "b"]);
});

test("rows and values which stand again are told from the new ones", () => {
  const replaced = { column: "height", value: "5", added: 102, above: 100, removed: 2, highest_before: "6", distinct: { removed: 2, added: 52, above: 50 } };
  assert.deepEqual(replacedRows(replaced), { removed: 2, again: 2, fresh: 100, values: { again: 2, fresh: 50 } });
  assert.deepEqual(replacedRows({ ...replaced, added: 10, above: 0, removed: 0, highest_before: null, distinct: undefined }),
    { removed: 0, again: 0, fresh: 10, values: null });
});

test("each value of the ruler begins the part at whose border it stands", () => {
  const column = { column: "height", value: "28", lowest: "0", highest: "32", highest_before: 29 as unknown as string, added: 5, removed: 2, above: 3 };
  assert.deepEqual(scale(column, { again: 2, fresh: 3 }), [["kept", 2, "0"], ["again", 1, "28"], ["fresh", 2, 30]]);
});
