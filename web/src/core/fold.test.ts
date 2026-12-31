import assert from "node:assert/strict";
import test from "node:test";
import { foldSteps, savedTogether } from "./fold.ts";

const N: any = { chain: { t: "collect", tables: ["blocks", "txs"] }, verify: { t: "check" } };

test("the records of a collect step's tables stand under its card", () => {
  const record: any = {
    "chain.blocks": { status: "done", rows: 10, preview: [{ a: 1 }] },
    "chain.txs": { status: "failed", rows: 21, error: "boom" },
    verify: { status: "blocked", blocked_by: "chain.txs" },
  };
  foldSteps(N, record);
  assert.deepEqual(Object.keys(record).sort(), ["chain", "verify"]);
  assert.equal(record.chain.status, "failed");
  assert.equal(record.chain.rows, 31);
  assert.equal(record.chain.error, "boom");
  assert.equal(record.chain.preview, undefined);
  assert.equal(record.verify.blocked_by, "chain");
  const once = structuredClone(record);
  foldSteps(N, record);
  assert.deepEqual(record, once);
});

test("the loads fed by one collect step are saved together", () => {
  const steps = { chain: { t: "collect" }, verify: { t: "chk" }, a: { t: "load" }, b: { t: "load" }, c: { t: "load" } };
  assert.deepEqual(savedTogether(steps, [["chain", "verify"], ["verify", "a"], ["chain", "b"]]), [["a", "b"]]);
  assert.deepEqual(savedTogether(steps, [["chain", "c"]]), []);
});
