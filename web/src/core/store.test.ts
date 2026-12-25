import assert from "node:assert/strict";
import test from "node:test";
import { placeBuilt, state } from "./store.ts";
import type { Step } from "./types.ts";

test("steps written on top of each other are tidied, as the old openGraph did", () => {
  const at = (t: string, y: number) => ({ t, x: 40, y, c: [], rules: [], n: t }) as unknown as Step;
  // The places of a new document search job: the table lies on the vectors until the rows move.
  state.N = { documents: at("file", 18), vectors: at("embed", 256), publish: at("load", 256) };
  state.E = [["documents", "vectors"], ["vectors", "publish"]];
  placeBuilt();
  assert.deepEqual(Object.values(state.N).map((n) => n.x), [800, 800, 800]);
  assert.equal(state.N.publish.y, state.B2 + 16);
});
