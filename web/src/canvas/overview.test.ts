import test from "node:test";
import assert from "node:assert/strict";
import en from "../../../icebrewer/en.json" with { type: "json" };
import { useStrings } from "../core/i18n.ts";
import { findSteps, isLarge, overview, type OverviewInput } from "./overview.ts";

useStrings(en as unknown as Record<string, string>);

const view = { boxWidth: 1000, boxHeight: 500, windowWidth: 1280, narrow: false };

test("a job is large by its count, its width or a full row", () => {
  assert.equal(isLarge([], view), false);
  assert.equal(isLarge([{ x: 0, y: 18 }], view), false);
  assert.equal(isLarge(Array.from({ length: 17 }, (_, i) => ({ x: 0, y: i })), view), true);
  assert.equal(isLarge([0, 1, 2, 3, 4].map((i) => ({ x: i * 248, y: 18 })), view), true);
});

test("an exact name is found first", () => {
  assert.deepEqual(findSteps({ a: { n: "orders old" }, b: { n: "orders" } }, "Orders"), ["b", "a"]);
});

test("the strips, their cells and what waits", () => {
  const step = (n: string, type: string) => ({ n, t: type, c: [] });
  const input: OverviewInput = {
    steps: { a: step("A", "file"), b: step("B", "file"), j: step("J", "join"), l: step("L", "load") },
    edges: [["a", "j"], ["b", "j"], ["j", "l"]],
    bandOf: (k) => (k === "j" ? "tr" : k === "l" ? "sv" : "co"),
    states: {},
    selected: null,
    inspected: null,
    search: "",
    narrow: false,
    previewed: false,
    written: () => false,
    starting: false,
    live: { matched: true, steps: { a: { status: "success", duration: 1.5 }, b: { status: "running" }, j: { status: "waiting" } } },
    fullOf: () => "full",
    kind: (type) => type,
  };
  const out = overview(input);
  assert.deepEqual(out.strips.map((s) => [s.done, s.total]), [[1, 2], [0, 1], [0, 1]]);
  assert.equal(out.strips[0].cells[1].station, null);
  assert.equal(out.strips[0].featured[0].key, "b");
  assert.equal(out.strips[0].cells[0].title, "A · a · full · Succeeded");
  assert.deepEqual(out.waits, [{ key: "j", title: "J · Waiting for B", rest: "" }]);
  assert.equal(out.longest, "Longest step · A · 1.50s");
});
