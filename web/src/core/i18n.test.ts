import assert from "node:assert/strict";
import { test } from "node:test";
import { fill, t, useStrings } from "./i18n.ts";

test("fill puts values in as they are and leaves other names", () => {
  assert.equal(fill("{a} and {b}", { a: "$&", c: 1 }), "$& and {b}");
  assert.equal(fill("{constructor}"), "{constructor}");
});

test("t reads the page's sentences", () => {
  useStrings({ filterOk: "OK {n}" });
  assert.equal(t("filterOk", { n: 2 }), "OK 2");
});
