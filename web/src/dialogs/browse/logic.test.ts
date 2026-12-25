import assert from "node:assert/strict";
import { test } from "node:test";
import { asWritten, crumbs, fileKind, fileSize, parentFolder, shownEntries } from "./logic.ts";

const say = { csv: "CSV", parquet: "Parquet", text: "Text" };

test("sizes and kinds", () => {
  assert.equal(fileSize(999, "en"), "999 B");
  assert.equal(fileSize(1500, "en"), "1.5 KB");
  assert.equal(fileKind("a.csv.gz", say), "CSV (gzip)");
  assert.equal(fileKind("a.constructor", say), "constructor");
});
test("folders", () => {
  assert.equal(parentFolder("/a"), "/");
  assert.deepEqual(crumbs("/a/b").map((c) => [c.text, c.folder, c.current]), [["/", "/", false], ["a /", "/a", false], ["b", "/a/b", true]]);
  assert.equal(asWritten("/p/d", "/p"), "d");
  assert.equal(asWritten("/p", "/p"), ".");
});
test("a capped listing is not filtered here", () => {
  const entries = [{ name: "Ab", dir: false, size: 1, modified: 0 }];
  assert.equal(shownEntries(entries, true, "zz").length, 0);
  assert.equal(shownEntries(entries, false, "zz").length, 1);
});
