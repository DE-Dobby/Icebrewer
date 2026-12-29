import assert from "node:assert/strict";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { exactType } from "./values.ts";

test("a type with no name of its own is said once", () => {
  useStrings({ typeLong: "Big integer" });
  assert.equal(exactType("time"), "time");
  assert.equal(exactType("binary"), "binary");
  assert.equal(exactType("long"), "Big integer · long");
});
