import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { openGraph, serialize } from "./model.ts";
import { draftOnly } from "./draft-only.ts";
import { blankRow } from "../steps/filter/logic.ts";

useStrings(JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8")));

const steps = {
  orders: { type: "file", x: 10, y: 20, path: "orders.csv", mode: "all" },
  paid: { type: "filter", x: 10, y: 140, condition: "\"amount\" > 100", inputs: ["orders"] },
  tidy: { type: "tidy", x: 10, y: 260, columns: { total: { from: "amount" } }, inputs: ["paid"] },
  checked: { type: "check", x: 10, y: 380, not_null: ["total"], inputs: ["tidy"] },
  summary: { type: "aggregate", x: 10, y: 500, group_by: "region", metrics: { n: "count(*)" }, inputs: ["checked"] },
  once: { type: "dedupe", x: 10, y: 620, key: ["region"], inputs: ["summary"] },
  code: { type: "python", x: 10, y: 740, code: "steps/x.py", inputs: ["once"] },
};
const amount = () => ({ ...blankRow(), col: "amount", type: "int64", op: "gt", a: "100" });
const file = openGraph(steps, {});

// What is done on the page, and whether the draft then holds more than the file.
const table: [string, (g: any) => void, boolean][] = [
  ["nothing", () => {}, false],
  ["a card moved", (g) => { g.N.paid.x = 300; }, false],
  ["filter rows which say what the file does", (g) => { g.N.paid.build = { match: "all", rows: [amount()] }; }, false],
  ["a second filter row with only its column", (g) => { g.N.paid.build = { match: "all", rows: [amount(), { ...blankRow(), col: "region", type: "text" }] }; }, true],
  ["an empty filter row", (g) => { g.N.paid.build = { match: "all", rows: [amount(), blankRow()] }; }, true],
  ["tidy rows as the file has them", (g) => { g.N.tidy.build = { edits: [{ name: "total", from: "amount", type: "" }], add: [] }; }, false],
  ["a column being added in tidy", (g) => { g.N.tidy.build = { edits: [], add: [], form: { name: "", expr: "" } }; }, true],
  ["a dropped column with a new name", (g) => { g.N.tidy.build = { edits: [{ name: "total", from: "amount", type: "", drop: true }], add: [] }; }, true],
  ["a check without its column", (g) => { g.N.checked.rules = [...g.N.checked.rules, { kind: "not_null", col: "", arg: "" }]; }, true],
  ["a metric line half typed", (g) => { g.N.summary.c[1][1] += "\nbig:"; delete g.N.summary.metricMap; }, true],
  ["a key column half typed", (g) => { g.N.once.c[0][1] += ", "; }, true],
  ["a name half typed", (g) => { g.N.paid.n = "paid or"; }, true],
  ["an emptied name", (g) => { g.N.paid.n = ""; g.N.paid.defaultTitle = false; }, true],
  ["another file for the code", (g) => { g.N.code.c[0][1] = "steps/y.py"; }, true],
  ["a step dragged in and not connected", (g) => { g.N.more = { ...g.N.paid, placing: {} }; }, true],
  ["an unconnected step", (g) => { g.N.more = { ...g.N.paid, build: undefined }; }, true],
  ["a step put in and not finished", (g) => { g.N.paid.insert = ["orders", "paid"]; }, true],
  ["a setting which the file leaves out", (g) => { g.N.orders.unreadable = "skip"; }, true],
];

for (const [what, change, held] of table)
  test(`draft only: ${what}`, () => {
    const page = openGraph(serialize(openGraph(steps, {}), true), {});
    change(page);
    assert.equal(draftOnly(page, file), held);
  });
