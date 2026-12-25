import test from "node:test";
import assert from "node:assert/strict";
import { fitNames, isLong, shortened, wrapParts } from "./names.ts";

// A card 10 characters wide, on one line.
const element = (text: string) => ({
  textContent: text,
  title: "",
  clientWidth: 10,
  clientHeight: 20,
  scrollHeight: 20,
  get scrollWidth() {
    return this.textContent.length;
  },
});

test("a long name loses its middle until it fits, a short one is left", () => {
  const long = element("abcdefghijklmnop"),
    short = element("abc");
  fitNames([{ el: long, name: "abcdefghijklmnop" }, { el: short, name: "abc" }], () => false);
  assert.equal(long.textContent, "abcde…lmnop");
  assert.equal(long.title, "abcdefghijklmnop");
  assert.equal(short.textContent, "abc");
});

test("wrap points, limits and the icon view's short names", () => {
  assert.deepEqual(wrapParts("a.b_c"), ["a.", "b_", "c"]);
  assert.deepEqual([isLong("x".repeat(13), false), isLong("x".repeat(13), true)], [true, false]);
  assert.equal(shortened("x".repeat(26)), "x".repeat(26));
  assert.equal(shortened("a".repeat(20) + "b".repeat(20)), "a".repeat(12) + "…" + "b".repeat(12));
});
