import test from "node:test";
import assert from "node:assert/strict";
import en from "../../../icebrewer/en.json" with { type: "json" };
import { useStrings } from "../core/i18n.ts";
import { condWords, joinedWords, loadWords, tidyWords } from "./words.ts";

useStrings(en as unknown as Record<string, string>);

test("a run date condition is said in words", () => {
  assert.equal(condWords('"day" = $run_date'), "day = Run date");
  assert.equal(condWords("amount > 1"), "amount > 1");
});

test("loads, joins and tidying", () => {
  assert.equal(loadWords({ c: [["", "t"], ["", "upsert"]] }, () => ["id"]), "Update by key · id");
  assert.equal(joinedWords([["id", "id"], ["a", "b"], ["", "x"]]), "id, a = b");
  assert.equal(tidyWords({}), en.tidyUnchanged);
});
