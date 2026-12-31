import assert from "node:assert/strict";
import { test } from "node:test";
import { fieldState, fieldsFor, holdsKey, masked, parseAddress } from "./model.ts";

test("a database address fills its fields and keeps the password out of the address", () => {
  const address = parseAddress(" postgresql://reader:p%40ss@db.example/shop ");
  assert.deepEqual(address.values, { user: "reader", host: "db.example", database: "shop", port: "5432" });
  assert.equal(address.password, "p@ss");
  assert.equal(address.href, "postgresql://reader@db.example/shop");
  assert.equal(address.tls, true);
  assert.equal(address.suggested, "shop_db");
});

test("a local database is reached without TLS unless the address asks", () => {
  assert.equal(parseAddress("mysql://u@localhost/1x").tls, false);
  assert.equal(parseAddress("mysql://u@localhost/1x").suggested, "_1x_db");
  assert.equal(parseAddress("mysql://u@[::1]/d?sslmode=verify-full").tls, true);
});

test("an address the form cannot take is refused", () => {
  for (const text of ["", "ftp://x", "s3://bucket/folder", "postgresql://h/d?x=1", "s3://b#a"])
    assert.throws(() => parseAddress(text), text);
});

test("only the required fields which the address left empty are asked for", () => {
  assert.deepEqual(fieldsFor("s3"), ["bucket", "user", "region", "endpoint"]);
  const state = fieldState("postgres", false, "postgresql://h/d", key => key === "host");
  assert.equal(state.host.hidden, true);
  assert.equal(state.user.hidden, false);
  assert.equal(state.port.hidden, true);
});

test("a web address is asked about unless its own form says what it is", () => {
  assert.equal(parseAddress("https://host/catalog").kind, "catalog");
  assert.equal(parseAddress("http://localhost:11434/v1").kind, "ai");
  assert.equal(parseAddress("https://api.openai.com/v1").kind, "ai");
  for (const text of ["https://host", "http://127.0.0.1:9000/btc/0123456789abcdef", "https://u:p@host", "https://host/x?key=1"])
    assert.equal(parseAddress(text).kind, "", text);
});

test("what may hold a key does not stand whole", () => {
  for (const [text, shown] of [
    ["https://u:p@host/x", "https://host/…"],
    ["http://127.0.0.1:9000/btc/0123456789abcdef", "http://127.0.0.1:9000/…"],
    ["https://host/x?token=abc", "https://host/…"],
  ]) {
    assert.ok(holdsKey(text));
    assert.equal(masked(text), shown);
  }
  assert.equal(masked("https://host/catalog"), "https://host/catalog");
});
