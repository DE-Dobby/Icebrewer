import assert from "node:assert/strict";
import { test } from "node:test";
import { fieldState, fieldsFor, parseAddress } from "./model.ts";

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
  for (const text of ["", "ftp://x", "s3://bucket/folder", "https://u:p@host", "postgresql://h/d?x=1", "s3://b#a"])
    assert.throws(() => parseAddress(text), text);
});

test("only the required fields which the address left empty are asked for", () => {
  assert.deepEqual(fieldsFor("s3"), ["bucket", "user", "region", "endpoint"]);
  const state = fieldState("postgres", false, "postgresql://h/d", key => key === "host");
  assert.equal(state.host.hidden, true);
  assert.equal(state.user.hidden, false);
  assert.equal(state.port.hidden, true);
});
