import assert from "node:assert/strict";
import test from "node:test";
import { useStrings } from "./i18n.ts";
import { openGraph } from "./model.ts";
import { inputsFor, stoppedSaid } from "./outcome.ts";
import { state } from "./store.ts";

useStrings(new Proxy({} as Record<string, string>, { get: (_, key) => String(key) }));

test("what a step below a collect step reads is followed through its tables", () => {
  const node = (output: string) => ({ type: "collect", collect: "chain", x: 1, y: 2, inputs: [], code: "code/a.py", tables: ["blocks", "txs"], output, connections: [] });
  const load = { type: "load", table: "d.blocks", mode: "upsert", key: "id", x: 3, y: 4, inputs: ["chain.blocks"] };
  Object.assign(state, openGraph({ "chain.blocks": node("blocks"), "chain.txs": node("txs"), a: load }, {}));
  assert.match(inputsFor("a").signature, /chain\.blocks/);
  assert.equal(inputsFor("a").valid, true);
  assert.match(inputsFor("chain").signature, /code\/a\.py/);
});

test("a stopped catch-up is said with the rounds which stay and how far they read", () => {
  const rounds = [
    { round: 1, state: "saved", label: "39" },
    { round: 2, state: "saved", label: "49" },
    { round: 3, state: "failed" },
  ];
  const run = { stopped: true, stopped_loaded: ["d.blocks"] };
  useStrings({ runStoppedKeptTo: "{count} up to {label}: {tables}", runStoppedKept: "{count}: {tables}", runStoppedAfter: "{tables}", runStoppedNone: "none" } as Record<string, string>);
  assert.equal(stoppedSaid(run, [undefined, { rounds }]), "2 up to 49: d.blocks");
  assert.equal(stoppedSaid({ ...run, steps: { a: { rounds: [{ round: 1, state: "saved" }] } } }), "1: d.blocks");
  assert.equal(stoppedSaid(run, [{}]), "d.blocks");
  assert.equal(stoppedSaid({ stopped: true, stopped_loaded: [] }, [{ rounds }]), "none");
});
