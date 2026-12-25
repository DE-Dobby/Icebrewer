import { test } from "node:test";
import assert from "node:assert/strict";
import { connectionChoices } from "./model.ts";

test("the empty choice comes first and an unknown connection stays", () => {
  assert.deepEqual(connectionChoices(["shop", "erp"], ""), ["", "shop", "erp"]);
  assert.deepEqual(connectionChoices(["shop"], "shop"), ["", "shop"]);
  assert.deepEqual(connectionChoices([], "gone"), ["", "gone"]);
});
