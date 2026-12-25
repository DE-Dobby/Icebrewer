import assert from "node:assert/strict";
import { test } from "node:test";
import { docFound, docPath, docView, shownDocs } from "./model.ts";

test("counts per document are taken as they are; files left out are named without counts", () => {
  const documents = { total: 2, list: [] };
  assert.equal(docFound({ documents, unreadable: [{ name: "a" }] }), documents);
  assert.deepEqual(docFound({ unreadable: [{ name: "a", reason: "r" }] }), {
    total: null, unreadable: 1, list: [{ name: "a", reason: "r", state: "unreadable" }],
  });
  assert.equal(docFound({ unreadable: [] }), null);
  assert.equal(docFound(undefined), null);
});

test("the unchanged ones are folded until opened or filtered", () => {
  const found = { total: 2, new: 1, same: 1, list: [{ name: "a", state: "new" as const }, { name: "b", state: "same" as const }] };
  const view = docView("k", found);
  assert.deepEqual(shownDocs(found, view).map((d) => d.name), ["a"]);
  view.open = true;
  assert.equal(shownDocs(found, view).length, 2);
  view.only = "same";
  assert.deepEqual(shownDocs(found, docView("k", found)).map((d) => d.name), ["b"]);
  // A filter whose state has gone is taken off.
  assert.equal(docView("k", { total: 1, new: 1, list: [] }).only, null);
});

test("paths of documents", () => {
  for (const path of ["a/b.MD", "x.pdf", "data/*", "a.{pdf,docx}"]) assert.ok(docPath(path), path);
  for (const path of ["a.csv", "", null]) assert.ok(!docPath(path), String(path));
});
