import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "../core/i18n.ts";
import { allChosen, apart, byDay, drawing, entry, headline, manyAuthors, PAGE, settingLabel, settingWords, stepIds, troubleWords, unmerged, valueText, valueWords } from "./model.ts";
import type { Difference, Item } from "./types.ts";

useStrings(JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8")));

const item = (over: Partial<Item> = {}): Item => ({
  id: "a", at: "2026-12-20T09:30:00Z", author: "me", kind: "save", title: null, first: false, jobs: ["daily"],
  counts: { added: 0, removed: 0, changed: 0, lines_added: 0, lines_removed: 0 },
  added: [], removed: [], changed: [], job_settings: [], ...over,
});
const named = (id: string, name: string | null = null) => ({ id, key: id, type: "filter", name });

test("a record without a title is told by the steps it touched", () => {
  assert.equal(headline(item({ title: "New rule" })), "New rule");
  assert.equal(headline(item({ first: true })), "First record of this job");
  assert.equal(headline(item({ added: [named("serve.by_product")] })), "by_product");
  assert.equal(headline(item({ added: [named("a"), named("b"), named("c", "Third")] })), "a, b and 1 more");
  assert.equal(headline(item()), "No change to the job");
});

test("a thousand records are grouped by their day", () => {
  const many = Array.from({ length: 1000 }, (_, i) => item({ id: String(i), at: new Date(2026, 11, 20, 0, -i).toISOString() }));
  const groups = byDay(many, "en", new Date(2026, 11, 20, 12));
  assert.equal(groups.reduce((n, g) => n + g.items.length, 0), 1000);
  assert.equal(groups[0].title, "Today");
  assert.equal(groups.length, 2);
  assert.ok(PAGE <= 500);
});

const steps = {
  orders: { type: "file", path: "orders.csv" },
  paid: { type: "filter", condition: "amount > 1", inputs: ["orders"] },
  out: { type: "load", table: "orders_out", mode: "replace", inputs: ["paid"] },
};
const difference = (over: Partial<Difference>): Difference => ({
  added: [], removed: [], changed: [], job: [], files: [], unreadable: false,
  counts: { added: 0, removed: 0, changed: 0, lines_added: 0, lines_removed: 0 }, ...over,
});
const version = (value: Record<string, any>) => ({ steps: value, ids: stepIds(value) });

test("the steps have the names the server compares them by", () => {
  assert.deepEqual({ ...stepIds(steps) }, { orders: "orders", paid: "paid", out: "serve.orders_out" });
});

test("a step which stayed stands at the same place above and below", () => {
  const after = {
    orders: steps.orders, paid: steps.paid,
    top: { type: "filter", condition: "amount > 9", inputs: ["paid"] },
    out: { ...steps.out, inputs: ["top"] },
  };
  const found = drawing(version(steps), version(after), difference({ added: [named("top")] }), {})!;
  const at = (side: typeof found.before, id: string) => side!.boxes.find((box) => box.id === id)!;
  for (const id of ["orders", "paid", "serve.orders_out"])
    assert.deepEqual([at(found.before, id).x, at(found.before, id).y], [at(found.after, id).x, at(found.after, id).y]);
  assert.equal(at(found.after, "top").state, "added");
  assert.deepEqual(found.gaps.map((gap) => gap.id), ["top"]);
  assert.equal(found.before!.steps, 3);
  assert.equal(found.after!.steps, 4);
  assert.ok(found.after!.lines.some((line) => line.state === "added"));
  assert.ok(found.before!.lines.some((line) => line.state === "removed"));
});

test("a removed step stays apart from a new one of its name, and a renamed one is one step", () => {
  const after = { orders: steps.orders, kept: { ...steps.paid }, out: { ...steps.out, inputs: ["kept"] } };
  const changed = [{ ...named("kept"), before_id: "paid", before_name: null, renamed: true, settings: [], code: [] }];
  const renamed = drawing(version(steps), version(after), difference({ changed }), {})!;
  assert.equal(renamed.before!.boxes.find((box) => box.id === "kept")!.state, "changed");
  assert.equal(renamed.gaps.length, 0);
  const swapped = drawing(version(steps), version(steps), difference({ added: [named("paid")], removed: [named("paid")] }), {})!;
  assert.equal(swapped.before!.boxes.find((box) => box.id === "paid\u0000")!.state, "removed");
  assert.equal(swapped.after!.boxes.find((box) => box.id === "paid")!.state, "added");
});

test("lines which the other version turns around do not make a circle", () => {
  const one = { a: { type: "filter", condition: "1" }, b: { type: "filter", condition: "2", inputs: ["a"] } };
  const two = { b: { type: "filter", condition: "2" }, a: { type: "filter", condition: "1", inputs: ["b"] } };
  assert.ok(drawing(version(one), version(two), difference({}), {}));
});

test("a version which cannot be drawn says so", () => {
  assert.equal(drawing(null, version({ x: { type: "unheard_of" } }), null, {}), null);
});

test("settings and values are said in words", () => {
  assert.equal(settingLabel("filter", "condition"), "Condition");
  assert.equal(settingLabel("filter", "something"), "something");
  assert.equal(valueText(null), "(empty)");
  assert.equal(valueText(["a", "b"]), "a, b");
  assert.equal(valueText({ id: "count(*)" }), "id: count(*)");
  assert.ok(troubleWords("failed", "disk full").includes("disk full"));
});

test("the marks of an unfinished merge are seen, and every conflict needs a side", () => {
  const line = (text: string) => ({ op: "added" as const, old: null, new: 1, text });
  const file = (text: string) => difference({ files: [{ path: "a.yaml", status: "changed", added: 1, removed: 0, lines: [line(text)] }] });
  assert.equal(unmerged(file("<<<<<<< HEAD")), true);
  assert.equal(unmerged(file("a: <<<<<<<")), false);
  const conflicts = [{ file: "a.yaml", entry: "transform.paid" }];
  assert.equal(allChosen(conflicts, {}), false);
  assert.equal(allChosen(conflicts, { "a.yaml": { "transform.paid": "ours" } }), true);
});

const changed = (settings: [string, unknown, unknown][], type = "join") => ({
  ...named("enrich", "Add region"), type, before_id: "enrich", before_name: "Add region", renamed: false, code: [],
  settings: settings.map(([setting, before, after]) => ({ setting, before, after })),
});

test("values are said in the words of the step settings", () => {
  assert.equal(valueWords("join", "how", "inner"), "Matches only");
  assert.equal(valueWords("join", "how", "left"), "All of the left");
  assert.equal(valueWords("load", "mode", "append"), "Append only");
  assert.equal(valueWords("file", "only_new", true), "New files only");
  assert.equal(valueWords("filter", "condition", "a > 1"), "a > 1");
});

test("one changed setting is shown before and after in the list", () => {
  const one = entry(item({ changed: [changed([["how", "inner", "left"]])] }));
  assert.deepEqual(one, { kind: "join", title: "Add region", lines: ["Matches only", "All of the left"] });
  assert.equal(entry(item({ changed: [changed([["how", "inner", "left"], ["key", "a", "b"]])] })).lines, null);
  const both = entry(item({ changed: [changed([["how", "inner", "left"]])], added: [named("new")] }));
  assert.equal(both.title, "Flow and settings");
  assert.equal(both.lines, null);
});

test("people are named only where records come from more than one", () => {
  assert.equal(manyAuthors([item(), item()]), false);
  assert.equal(manyAuthors([item({ author: "a" }), item({ author: "b" })]), true);
});

test("two long values which begin alike are cut to where they differ", () => {
  const start = "status in ('paid', 'delivered') and amount > 0 and region = ";
  const [before, after] = apart(start + "'north'", start + "'south'");
  assert.ok(before.length < 30 && before.startsWith("…") && before.endsWith("'north'"), before);
  assert.ok(after.startsWith("…") && after.endsWith("'south'"), after);
  assert.deepEqual(apart("amount > 0", "amount > 5"), ["amount > 0", "amount > 5"]);
});

test("under a box stand the changed values where they fit, and a new table is marked", () => {
  const two = (a: unknown, b: unknown) => [{ setting: "mode", before: "append", after: a }, { setting: "key", before: null, after: b }];
  const step = (settings: any[]) => ({ ...named("serve.orders_out"), type: "load", before_id: "serve.orders_out", before_name: null, renamed: false, settings, code: [] });
  const words = (settings: any[]) => drawing(version(steps), version(steps), difference({ changed: [step(settings)] }), {})!
    .after!.boxes.find((box) => box.id === "serve.orders_out")!.words;
  assert.equal(words(two("upsert", "id")), "Update by key, id");
  assert.equal(words(two("upsert", "customer_number, order_day")), "2 settings");

  const after = { ...steps, more: { type: "load", table: "more_out", mode: "append", inputs: ["paid"] } };
  const added = drawing(version(steps), version(after), difference({ added: [named("serve.more_out")] }), {})!;
  assert.equal(added.after!.boxes.find((box) => box.id === "serve.more_out")!.words, "New table");
  assert.equal(settingWords("union", "inputs", ["paid"], { paid: "Paid ones" }), "Paid ones");
});

test("the columns of a drawing stand close, so that a long flow is wide rather than tiny", () => {
  const found = drawing(null, version(steps), null, {})!;
  const columns = [...new Set(found.after!.boxes.map((box) => box.x))].sort((a, b) => a - b);
  assert.deepEqual(columns, [8, 152, 296]);
});

test("the settings of a Python step are named as its panel says them", () => {
  assert.equal(settingLabel("python", "settings"), "Values the code takes");
  assert.equal(settingLabel("python", "time_limit"), "Time limit (seconds)");
});
