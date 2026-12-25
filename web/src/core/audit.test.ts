import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { redraw, replaceGraph, state } from "./store.ts";

const en = JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8"));
useStrings({ ...en.raised, ...en });

test("an append after saved new files stops the run and says why", () => {
  replaceGraph({
    orders: { type: "file", path: "orders.csv", only_new: true, save_raw: "raw.orders" },
    load: { type: "load", table: "sales.orders", mode: "append", inputs: ["orders"] },
  }, {});
  redraw();
  assert.match(state.rawConflict, /^sales\.orders would append the whole saved table/);
  state.N.load.c[1][1] = "overwrite";
  redraw();
  assert.equal(state.rawConflict, "");
});
