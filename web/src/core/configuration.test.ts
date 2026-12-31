import assert from "node:assert/strict";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { schema } from "./kinds.ts";
import { openGraph } from "./model.ts";
import { unchanged } from "./ran.ts";
import { configuration, graphKey, on, resetHistory, serialize, state, undoEdit, edit } from "./store.ts";

useStrings(new Proxy({} as Record<string, string>, { get: (_, key) => String(key) }));

// Every setting of every kind of step: what a job holds, and another value of it.
// A setting which is new to the schema has to be listed here, or this fails.
const kinds: Record<keyof typeof schema, [Record<string, unknown>, Record<string, unknown>]> = {
  file: [{ type: "file", path: "a.csv", save_raw: "raw.a" }, { path: "b.csv", only_new: true, delimiter: ";", encoding: "cp949", header: false,
    parts: { pages: "1" }, unreadable: "stop", types: { id: "string" }, read: "all", save_raw: "raw.b", overwrite_raw: true }],
  db: [{ type: "database", connection: "c", table: "t", incremental: "id" }, { connection: "d", table: "u", query: "SELECT 1", row_limit: 5,
    date_column: "day", incremental: "ts", overlap: 2, save_raw: "raw.t" }],
  ice: [{ type: "iceberg", table: "a.b" }, { table: "a.c", snapshot: "1", read: "all" }],
  split: [{ type: "split", split: 100 }, { split: 200, overlap: 5, cite: true }],
  embed: [{ type: "embed", embed: "text" }, { embed: "body", model: "m" }],
  filt: [{ type: "filter", condition: "a > 1" }, { condition: "a > 2" }],
  cols: [{ type: "tidy", columns: {} }, { columns: { b: { from: "a" } }, skip: ["a"] }],
  union: [{ type: "union" }, { fill_missing: true }],
  join: [{ type: "join", key: "id" }, { key: "no", how: "left", take: ["a"] }],
  agg: [{ type: "aggregate", group_by: "a", metrics: "n: count(*)" }, { group_by: "b", metrics: "s: sum(a)" }],
  dd: [{ type: "dedupe", key: "id" }, { key: "no", keep: "last" }],
  sql: [{ type: "sql", query: "SELECT 1" }, { query: "SELECT 2" }],
  py: [{ type: "python", code: "a.py", settings: { keep: 10 } }, { code: "b.py", settings: { keep: 3 }, time_limit: 60 }],
  collect: [{ type: "collect", collect: "step", code: "a.py" }, { code: "b.py", tables: ["a"], connections: ["n"], settings: { per_run: 2 }, time_limit: 60 }],
  chk: [{ type: "check", min_rows: 1 }, { unique: "id", min_rows: 2, not_null: ["a"], range: { a: [1, 2] },
    values: { a: ["x"] }, exists_in: { a: "t.id" }, search: { question: "q" } }],
  load: [{ type: "load", table: "a.b", mode: "append" }, { table: "a.c", mode: "overwrite", key: "id", replace_by: "day",
    columns: { a: { required: true } }, skip: ["a"], table_options: { sort: ["a"] }, date_column: "day",
    new_columns: "add", remove_missing: true }],
};

const open = (spec: Record<string, unknown>) => openGraph({ step: { ...spec, x: 1, y: 1 } }, {});

test("every setting of the schema is tried below", () => {
  for (const [kind, [type, ...fields]] of Object.entries(schema)) {
    const [base, others] = kinds[kind as keyof typeof schema];
    assert.equal(base.type, type);
    for (const field of fields) assert.ok(field in base || field in others, `${kind}.${field}`);
  }
});

test("a change of any setting is an edit, which Undo and Redo take back and forth", () => {
  let edits = 0;
  on("edited", () => edits++);
  for (const [kind, [base, others]] of Object.entries(kinds))
    for (const [name, value] of Object.entries(others)) {
      const said = `${kind}.${name}`;
      ({ N: state.N, E: state.E } = open(base));
      resetHistory();
      edit(() => {}); // The cards are put into their rows.
      resetHistory();
      const before = graphKey(), was = configuration(), then = edits;
      edit(() => void (state.N = open({ ...base, [name]: value }).N));
      // An edit is what sends the draft and takes the counts off the cards.
      assert.equal(edits, then + 1, said);
      const after = graphKey();
      assert.notEqual(after, before, said);
      assert.equal(unchanged(before, after).size, 0, said);
      undoEdit();
      assert.equal(graphKey(), before, said);
      assert.equal(configuration(), was, said);
      // And the counts of the last run are shown again.
      assert.equal(unchanged(before, graphKey()).size, 1, said);
      undoEdit(true);
      assert.equal(graphKey(), after, said);
    }
});

test("what a run says of a step is no edit", () => {
  ({ N: state.N, E: state.E } = open(kinds.py[0]));
  const before = configuration();
  Object.assign(state.N.step, { record: {}, v: [], r: "1", h: [], error: "no", sn: [], cur: 0, previousError: "no", sqlMode: true, tableKind: "new" });
  assert.equal(configuration(), before);
});

test("the draft holds the settings of a Python step", () => {
  ({ N: state.N, E: state.E } = open({ ...kinds.py[0], time_limit: 60 }));
  assert.deepEqual([serialize(true).step.settings, serialize(true).step.time_limit], [{ keep: 10 }, 60]);
});
