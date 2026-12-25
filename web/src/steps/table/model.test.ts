import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "../../core/i18n.ts";
import * as m from "./model.ts";

const { raised, ...labels } = JSON.parse(readFileSync(new URL("../../../../icebrewer/en.json", import.meta.url), "utf8"));
useStrings({ ...labels, ...raised });

const w: m.Words = {
  columnsFrom: (text) => text.split(",").map((x) => x.trim()),
  columnText: (names) => names.join(", "),
  nameMap: (entries) => Object.assign(Object.create(null), Object.fromEntries(entries)),
  num: String,
};
const step = (extra: Partial<m.TableStep> = {}): m.TableStep => ({
  t: "load", n: "x", c: [["Table", "a.b"], ["Mode", "upsert"], ["Key", "id"], ["Group", ""]], ...extra,
});
const incoming = [{ name: "id", type: "long" }, { name: "price", type: "decimal(10, 2)", example: "1.50" }];

test("mapped columns follow renames, leave-outs and columns which no longer arrive", () => {
  const n = step({ columns: { cost: { from: "price" }, old: { type: "int" } }, skip: ["id", "gone"] });
  const rows = m.mappedColumns(n, incoming);
  assert.deepEqual(rows.map((r) => [r.source, r.name, r.include, !!r.missing, r.type]), [
    ["id", "id", false, false, "long"], ["price", "cost", true, false, "decimal(10,2)"], ["old", "old", true, true, "int"],
  ]);
  assert.deepEqual(m.notArriving(n, incoming), ["old", "gone"]);
});

test("a table takes the rows or names what does not fit", () => {
  assert.deepEqual(m.compareTable(step(), incoming, [{ name: "id", type: "long" }, { name: "price", type: "decimal(10,2)" }]), []);
  assert.deepEqual(m.compareTable(step(), [{ name: "id", type: "long", into: [] }, incoming[1]], [{ name: "id", type: "int" }]), ["id", "price"]);
});

test("partitions, sorts and the words of a load type", () => {
  assert.deepEqual(m.partOf("day(at)"), ["at", "day"]);
  assert.equal(m.partText("at", "identity"), "at");
  assert.deepEqual(m.sortOf("at DESC"), ["at", "desc"]);
  assert.equal(m.sortLabel("at desc"), "at · Descending");
  assert.equal(m.withOption(step({ table_options: { sort: ["a"] } }), "sort", [""], w), undefined);
  assert.equal(m.loadWords(step(), w), "Update by key · id");
  assert.ok(m.goneLimit("20%") && m.goneLimit(true) && !m.goneLimit("101%") && !m.goneLimit("20"));
});

test("the finder lists a schema, or what a search finds and the typed name", () => {
  const data = { schemas: [{ name: "e", tables: 0 }, { name: "a", tables: 2 }], tables: [{ schema: "a", name: "b" }, { schema: "a", name: "bc" }] };
  assert.equal(m.shownSchema(data, "none"), "a");
  assert.deepEqual(m.finderItems(data, "", "a").items.map((i) => i.label), ["b", "bc"]);
  assert.deepEqual(m.finderItems(data, "a.z", "a").items.map((i) => [i.name, !!i.typed]), [["a.z", true]]);
});

test("the columns dialog writes only what differs", () => {
  const n = step();
  const { rows, stale } = m.buildRows(n, incoming, false, w);
  m.applyColumns(n, rows, stale, false, w);
  assert.equal(n.columns, undefined);
  rows[0].name = "key";
  rows[1].include = false;
  m.applyColumns(n, rows, stale, false, w);
  assert.equal(n.c[2][1], "key");
  assert.deepEqual({ ...n.columns!.key }, { from: "id", required: true });
  assert.deepEqual(n.skip, ["price"]);
  rows[0].name = "";
  m.applyColumns(n, rows, stale, false, w);
  assert.equal(n.pendingColumns!.length, 2);
  assert.equal(m.columnsMessage(n, rows, false, w), m.rowProblem(rows, w)![2]);
});

test("choosing a source for a table column gives the earlier one its name back", () => {
  const n = step({ columns: { total: { from: "price" } } });
  const { rows } = m.buildRows(n, incoming, true, w);
  const next = m.chooseSource(rows, "total", "id");
  assert.deepEqual(next.map((r) => [r.source, r.name, r.include]), [["id", "total", true], ["price", "price", true]]);
});

test("the column of a failed run", () => {
  const message = (raised.requiredNull as string).replace(/\{column\}/g, "id").replace(/\{\w+\}/g, "3");
  assert.equal(m.conversionColumn("ValueError: " + message), "id");
  assert.equal(m.conversionColumn("something else"), undefined);
});
