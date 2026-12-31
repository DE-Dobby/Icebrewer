import assert from "node:assert/strict";
import { test } from "node:test";
import { EXAMPLES, shortValue, STARTER, starterCode, tableName, untouched, type Example } from "./logic.ts";

test("a long position is cut", () => {
  assert.equal(shortValue({ a: 1 }), '{"a":1}');
  assert.equal(shortValue("x".repeat(200), 10), '"xxxxxxxxx…');
});

test("a table name is taken once", () => {
  assert.equal(tableName(" txs ", ["blocks"]), "txs");
  assert.equal(tableName("blocks", ["blocks"]), null);
  assert.equal(tableName("Two words", []), null);
});

test("new code takes each chosen connection, and follows it while untouched", () => {
  assert.equal(starterCode([]), STARTER);
  assert.match(starterCode(["shop", "node"]), /def collect\(position=None, \*, shop, node\):/);
  assert.equal(untouched(starterCode(["shop"])), null);
  assert.equal(untouched(STARTER), null);
  assert.equal(untouched(STARTER + "# mine\n"), undefined);
  for (const kind of Object.keys(EXAMPLES) as Example[]) {
    const code = starterCode(["shop", "key"], kind);
    assert.match(code, /\*, shop, key\):/);
    assert.match(code, /urlopen\(/);
    assert.doesNotMatch(code, /ARGS|FIRST/);
    assert.equal(untouched(code), kind);
  }
  // A name which Python cannot take as an argument is left to the person.
  assert.equal(starterCode(["class"]), STARTER);
});
