import assert from "node:assert/strict";
import test from "node:test";
import en from "../../../icebrewer/en.json" with { type: "json" };
import ko from "../../../icebrewer/ko.json" with { type: "json" };
import { useStrings } from "../core/i18n.ts";
import { redraw, state } from "../core/store.ts";
import type { Step } from "../core/types.ts";
import { flow, isOld, nextAction, signatures, sourceOf } from "./state.ts";
import { checksMark, rowsMark, size, stepMark, tableMark } from "./words.ts";

const say = (words: any) => useStrings({ ...words, ...words.raised });
say(en);
const step = (t: string, ...c: string[]) => ({ t, x: 0, y: 0, n: t, c: c.map((v) => ["", v]), rules: [] }) as unknown as Step;
const ok = (more = {}) => ({ state: "ok" as const, signature: 0, ...more });

test("a left join is never said to drop rows", () => {
  const join = (how: string, account: object) => rowsMark({ t: "join", c: [["", how]] } as any, 4, account).text;
  assert.equal(join("left", { unmatched_left: 1, unmatched_right: 2 }), "⚠ 4 rows · 1 unmatched");
  for (const how of ["left", "right", "full"]) assert.doesNotMatch(join(how, { unmatched_left: 1, unmatched_right: 2 })!, /drop/i);
  assert.match(join("inner", { unmatched_left: 1 })!, /drop/i);
  // More rows than before are worse than a missing partner.
  assert.match(join("inner", { unmatched_left: 1, added_left: 3 })!, /3/);
  assert.equal(join("left", { unmatched_left: 0, unmatched_right: 2 }), "4 rows");
});

test("what a card must say is not cut off", () => {
  const mark = rowsMark({ t: "join", c: [["", "left"]] } as any, 4285714, { unmatched_left: 8571 });
  assert.match(mark.text, /^⚠ 8,571/);
  assert.match(mark.label!, /^4,285,714/);
  assert.equal(mark.tone, "caution");
});

test("the marks of tables, checks and parts", () => {
  assert.equal(tableMark("overwrite", { current: 3, after: 5 })!.text, "3 → 5 rows");
  assert.equal(tableMark("overwrite", { current: 0, after: 5, new_table: true }), undefined);
  assert.equal(tableMark("append", { rows: 3 }), undefined);
  assert.equal(checksMark([{ ok: true }, { ok: false }])!.tone, "bad");
  assert.equal(checksMark([]), undefined);
  assert.equal(size(302_000_000), "302 MB");
  assert.equal(size(10), "1 KB");
  // A count over a part of the rows is not shown.
  assert.doesNotMatch(stepMark(step("filt", "a > 1"), ok({ whole: false, taken: 640 }))!.text, /\d/);
  assert.equal(stepMark(step("filt"), { state: "error", signature: 0, error: "long", short_error: "short" })!.text, "✕ short");
  say(ko);
  assert.equal(rowsMark({ t: "join", c: [["", "left"]] } as any, 42, { unmatched_left: 1 }).text, "⚠ 42행 · 1행 짝 없음");
  say(en);
});

test("figures belong to the settings they were calculated with", () => {
  const strange = "__proto__";
  state.N = Object.create(null);
  Object.assign(state.N, { a: step("file", "a.csv", ...Array(12).fill("")), t: step("load", "s.t", "append", ...Array(8).fill("")) });
  state.N[strange] = step("filt", "x > 1");
  state.E = [["a", strange], [strange, "t"]];
  redraw();
  assert.equal(sourceOf("t"), strange);
  const now = signatures();
  assert.ok(now.a && now[strange]);
  flow.steps[strange] = ok({ whole: true, rows: 1, signature: now[strange] });
  flow.steps.a = ok({ whole: true, rows: 1, signature: now.a });
  flow.scope = "all";
  state.flowing = true;
  assert.equal(isOld(strange), false);
  assert.equal(nextAction(), "again");

  // Moving or naming a step changes nothing of it. Its settings do, and so do those before it.
  state.N[strange].x = 50;
  redraw();
  assert.equal(isOld(strange), false);
  state.N.a.c[0][1] = "b.csv";
  redraw();
  assert.equal(isOld(strange), true);
  assert.equal(nextAction(), "preview");
  state.N.a.c[0][1] = "a.csv";
  redraw();
  assert.equal(isOld(strange), false);

  flow.scope = "head";
  assert.equal(nextAction(), "all");
  flow.asking = "all";
  assert.notEqual(nextAction(), "stop");
  flow.shown = true;
  assert.equal(nextAction(), "stop");
  flow.asking = null;
  flow.shown = false;
});
