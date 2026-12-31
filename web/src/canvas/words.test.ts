import test from "node:test";
import assert from "node:assert/strict";
import en from "../../../icebrewer/en.json" with { type: "json" };
import { useStrings } from "../core/i18n.ts";
import { condWords, fileNotes, joinedWords, loadWords, tidyWords, warningText } from "./words.ts";

useStrings(en as unknown as Record<string, string>);

test("a run date condition is said in words", () => {
  assert.equal(condWords('"day" = $run_date'), "day = Run date");
  assert.equal(condWords("amount > 1"), "amount > 1");
});

test("loads, joins and tidying", () => {
  assert.equal(loadWords({ c: [["", "t"], ["", "upsert"]] }, () => ["id"]), "Update by key · id");
  assert.equal(loadWords({ c: [["", "t"], ["", "replace_from"]], replaceColumn: "height" }, () => []), "replaced from height");
  assert.equal(joinedWords([["id", "id"], ["a", "b"], ["", "x"]]), "id, a = b");
  assert.equal(tidyWords({}), en.tidyUnchanged);
});

test("a warning of an unknown kind is not said as multiplied rows", () => {
  assert.equal(warningText({ added_left: 2 }, { kind: "newKind" }), en.warning + " · newKind");
  assert.match(warningText({ added_left: 2 }, { kind: "multiplied" }), new RegExp("^" + en.multiplied));
});

test("what a record says of the file a step read", () => {
  assert.deepEqual(fileNotes({}, "a"), []);
  const [ignored, list] = fileNotes({ unreadable_ignored: true, wrapped_list: "Data" }, "a");
  assert.equal(ignored, en.unreadableIgnored);
  assert.match(list, /SELECT unnest\("Data"\) AS item FROM a$/);
  assert.match(fileNotes({ wrapped_list: "data" }, "a")[0], /unnest\(data\)/);
});
