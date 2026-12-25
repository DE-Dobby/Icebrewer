import test from "node:test";
import assert from "node:assert/strict";
import en from "../../../icebrewer/en.json" with { type: "json" };
import { useStrings } from "../core/i18n.ts";
import { cardDetail, cardView, station, type CardInput, type CardStep, type CardWords } from "./cards.ts";

useStrings(en as unknown as Record<string, string>);

const words: CardWords = {
  kind: (type) => ({ filt: "Filter", load: "Table" })[type] ?? type,
  filter: (sql) => "[" + sql + "]",
  tidy: () => "tidied",
  load: () => "Append",
  joined: () => "id",
  stepName: (k) => k.toUpperCase(),
  database: () => "postgres",
  warning: (_, w) => String(w),
};
const step = (t: string, c: string[], more: Partial<CardStep> = {}): CardStep => ({
  t,
  n: "name",
  c: c.map((v) => ["", v]),
  ...more,
});
const input = (more: Partial<CardInput> = {}): CardInput => ({
  key: "k",
  step: step("filt", ["a > 1"]),
  band: "tr",
  state: "new",
  selected: false,
  takesInput: true,
  hasOutput: false,
  inputs: [],
  nameOf: (k) => k,
  words,
  previewed: false,
  written: false,
  starting: false,
  unfinished: "",
  changed: false,
  ...more,
});

test("the words of a card", () => {
  assert.deepEqual(cardDetail(step("file", ["/x/{run_date}/a.csv.gz"]), "k", [], words), {
    kind: "CSV",
    detail: "a.csv.gz",
    full: "CSV · /x/{run_date}/a.csv.gz",
  });
  assert.equal(cardDetail(step("agg", ["city", "total: sum(price)"]), "k", [], words).detail, "price by city");
  assert.equal(cardDetail(step("union", ["strict"]), "k", ["a", "b"], words).detail, "A, B");
  assert.equal(cardDetail(step("sql", ["select * from t where a>=2;"]), "k", [], words).detail, "a>=2");
  assert.equal(cardDetail(step("chk", ["id", ""]), "k", [], words).detail, "1 rule");
});

test("a card at rest", () => {
  const v = cardView(input({ selected: true, changed: true }));
  assert.equal(v.className, "n tr new s");
  assert.equal(v.title, "name · Filter · [a > 1]");
  assert.equal(v.label, "name · Filter · [a > 1] · Changed");
  assert.equal(v.status, "");
  assert.equal(v.output, "end");
});

test("an unfinished card says what is left and hides the changed mark", () => {
  const v = cardView(input({ unfinished: "1 setting left", changed: true }));
  assert.deepEqual([v.status, v.unfinished, v.changed], ["! 1 setting left", true, false]);
});

test("warnings mark a step which succeeded", () => {
  const s = step("load", ["ns.t"], { r: "3 rows", record: { account: { warnings: ["odd"] } } });
  const v = cardView(input({ step: s, band: "sv", state: "ok", written: true }));
  assert.equal(v.className, "n sv ok warned");
  assert.equal(v.warning, "odd");
  assert.equal(v.full, "ns.t · odd");
  assert.equal(v.station.style, "written");
  assert.equal(v.output, null);
});

test("a run in progress", () => {
  const live = { matched: true, steps: { k: { status: "running", duration: 2.9 } } };
  const v = cardView(input({ state: "ok", live }));
  assert.equal(v.className, "n tr running");
  assert.equal(v.status, "● 2s");
  assert.equal(v.station.symbol, "art-bear");
  const waiting = cardView(
    input({ inputs: ["a", "b"], live: { matched: true, steps: { k: { status: "waiting" }, a: { status: "done" }, b: { status: "running" } } } }),
  );
  assert.equal(waiting.status, "1 of 2 ready");
  assert.match(waiting.title, /Waiting for b$/);
  assert.equal(cardView(input({ live: { matched: false, steps: live.steps } })).status, "");
  assert.equal(cardView(input({ state: "failed", starting: true })).className, "n tr waiting");
});

test("the drawing of a kind", () => {
  assert.equal(station("tr", "filt", "new").symbol, "kind-filt");
});
