import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fill, t, useStrings } from "../../core/i18n.ts";
import { openGraph, serialize } from "../../core/model.ts";
import { chosenLine, headerChange, headerFault, headerFor, typesFor, type Line, type Top } from "./header.ts";

useStrings(JSON.parse(readFileSync(new URL("../../../../icebrewer/en.json", import.meta.url), "utf8")));

const line = (n: number, text: string, usable = true): Line => ({ line: n, text, fields: text.split(","), usable });
const titled: Top = {
  file: "a.csv", several: false, first: 1, width: 3, guess: 3, found: null, missing: [],
  lines: [line(1, "report", false), line(2, "x,,", false), line(3, "no,item,amount"), line(4, "1,cup,12")],
};
const plain: Top = { ...titled, guess: 1, lines: [line(1, "no,item,amount"), line(2, "1,cup,12")] };

test("a plain file writes nothing, a header below titles its names", () => {
  assert.equal(headerFor(plain, plain.lines[0], ""), "");
  assert.equal(headerFor(plain, plain.lines[0], "true"), "true");
  assert.equal(headerFor(plain, plain.lines[0], "false"), "");
  assert.deepEqual(headerFor(titled, titled.lines[2], ""), ["no", "item", "amount"]);
  // Names which are kept already go on being kept.
  assert.deepEqual(headerFor(plain, plain.lines[0], ["a"]), ["no", "item", "amount"]);
});

test("the chosen line is the click, then the kept names, then the guess", () => {
  assert.equal(chosenLine(titled, "", null), 3);
  assert.equal(chosenLine(titled, "", 4), 4);
  assert.equal(chosenLine({ ...titled, found: 4 }, ["1"], null), 4);
  assert.equal(chosenLine(titled, ["gone"], null), 3);
  assert.equal(chosenLine(titled, "false", 3), null);
});

test("a line which cannot name the columns says why", () => {
  assert.equal(headerFault(titled, "", titled.lines[0]), t("headerWidth"));
  assert.equal(headerFault(titled, "", titled.lines[1]), t("headerNames"));
  assert.equal(headerFault(titled, "", titled.lines[2]), "");
  assert.equal(headerFault(titled, "false", undefined), t("headerlessTitles"));
  assert.equal(headerFault(plain, "false", undefined), "");
});

test("a line whose names stand above it too is not the one a run reads", () => {
  const twice: Top = { ...titled, lines: [line(1, "no,item,amount"), line(2, "1,cup,12"), line(5, "no,item,amount")] };
  assert.equal(headerFault(twice, "", twice.lines[2]), fill(t("headerAbove"), { n: 1 }));
  assert.equal(headerFault(twice, "", twice.lines[0]), "");
});

test("a type comes back with the name of its column", () => {
  const aside = {}, names = ["no", "item"], data = ["1", "cup"];
  const other = typesFor({ no: "text", item: "date" }, aside, names, data);
  assert.deepEqual({ ...other }, {});
  assert.deepEqual({ ...typesFor(other, aside, data, names) }, { no: "text", item: "date" });
});

test("only a name which went is a change", () => {
  assert.equal(headerChange(["a"], ["a", "b"]), null);
  assert.deepEqual(headerChange(["a", "b"], ["c", "a"]), { gone: ["b"], added: ["c"] });
});

test("the names go through the graph and back", () => {
  for (const header of [["no", "a, b"], true, false]) {
    const steps = { s: { type: "file", x: 1, y: 2, path: "a.csv", header } };
    assert.deepEqual(serialize(openGraph(steps, {})).s.header, header);
  }
});
