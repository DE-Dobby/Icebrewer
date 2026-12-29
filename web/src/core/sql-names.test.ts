import assert from "node:assert/strict";
import test from "node:test";
import { renameTable, tableNames } from "./sql-names.ts";

test("a table name follows with its columns, and texts and comments stay", () => {
  assert.equal(
    renameTable("SELECT a.id, 'from a' FROM A -- from a\nJOIN \"a\" t ON t.id = a.id", "a", "kept"),
    "SELECT kept.id, 'from a' FROM kept -- from a\nJOIN \"kept\" t ON t.id = kept.id",
  );
  assert.equal(renameTable("select * from a", "a", "filter"), 'select * from "filter"');
});

test("a name which may be something else is left alone", () => {
  for (const sql of [
    "SELECT a FROM a",
    "SELECT * FROM b AS a",
    "SELECT * FROM b a",
    "SELECT * FROM b, a",
    "WITH a AS (SELECT 1) SELECT * FROM a",
    "SELECT extract(year FROM a) FROM b",
    "SELECT * FROM b WHERE x IS DISTINCT FROM a",
    "SELECT * FROM a, f",
  ]) assert.equal(renameTable(sql, "a", "f"), null, sql);
});

test("the tables a SQL reads", () => {
  assert.deepEqual(tableNames("WITH w AS (SELECT * FROM a) SELECT trim(x FROM y) FROM w JOIN b USING (id)"), ["a", "b"]);
});

test("texts, comments and names are read as DataFusion reads them", () => {
  // None of these holds the table before the last FROM.
  for (const before of [
    "$$ from a $$",
    "$t$ $$ from a $t$",
    "E'\\' from a '",
    "'x\\'' from a '",
    "1 /* o /* i */ from a */",
    "'a' -- from a\n",
  ]) assert.equal(renameTable(`SELECT ${before} FROM a`, "a", "kept"), `SELECT ${before} FROM kept`, before);
  assert.equal(renameTable("SELECT * FROM `a`", "a", "kept"), "SELECT * FROM `kept`");
  assert.equal(renameTable("SELECT * FROM a", "a", "my-step"), 'SELECT * FROM "my-step"');
  // What has no end cannot be told apart, so nothing is changed.
  for (const sql of ["SELECT * FROM a /* open", "SELECT * FROM a WHERE x = 'open", "SELECT $$ FROM a", 'SELECT * FROM a WHERE "open'])
    assert.equal(renameTable(sql, "a", "f"), null, sql);
  assert.deepEqual(tableNames("SELECT * FROM x y, a, z"), ["x", "a", "z"]);
  assert.deepEqual(tableNames("WITH c (i) AS (SELECT id FROM a) SELECT * FROM c"), ["a"]);
  assert.equal(renameTable("SELECT * FROM a", "a", "Paid"), 'SELECT * FROM "Paid"');
});

test("a table named with the schema is the input of that name", () => {
  for (const table of ["public.a", '"public"."a"', "datafusion.public.a", "Public.A"]) {
    const sql = `SELECT ${table}.id FROM ${table} JOIN b ON b.id = ${table}.id`;
    assert.deepEqual(tableNames(sql), ["a", "b"], sql);
    assert.equal(renameTable(sql, "a", "kept"), sql.replace(/\b[aA]\b/g, "kept"), sql);
  }
  assert.deepEqual(tableNames("SELECT * FROM b, public.a"), ["b", "a"]);
  // Another schema or catalog is not the input, and a table may be called public.
  for (const sql of ["SELECT * FROM other.a", 'SELECT * FROM "Public".a', "SELECT * FROM other.public.a", "SELECT * FROM datafusion.other.a"]) {
    assert.deepEqual(tableNames(sql), [], sql);
    assert.equal(renameTable(sql, "a", "kept"), null, sql);
  }
  assert.equal(renameTable("SELECT public.id FROM public", "public", "kept"), "SELECT kept.id FROM kept");
});
