import assert from "node:assert/strict";
import { test } from "node:test";
import { overridden, parseAddress, suggestedName } from "./address.ts";

test("a database address fills the fields", () => {
  const found = parseAddress(" postgresql://reader:p%40ss@db.example.com/shop ")!;
  assert.deepEqual(found.fields, { user: "reader", host: "db.example.com", database: "shop", port: "5432" });
  assert.equal(found.password, "p@ss");
  assert.equal(found.href, "postgresql://reader@db.example.com/shop");
  assert.equal(found.tls, true);
  assert.equal(found.base, "shop_db");
});

test("this computer needs no TLS, and the address may say", () => {
  assert.equal(parseAddress("mysql://localhost")!.tls, false);
  assert.equal(parseAddress("mysql://localhost?sslmode=verify-full")!.tls, true);
});

test("anything else is refused", () => {
  for (const text of ["s3://bucket", "https://x", "postgresql://h/x?a=1", "not an address"]) assert.equal(parseAddress(text), null);
  assert.equal(suggestedName("2 Shop-db"), "_2_shop_db");
});

test("a fixed location is named when it decides something", () => {
  const catalog = { kind: "catalog", name: "work" };
  assert.equal(overridden({ override: "warehouse", catalog: "local", items: [] }), "warehouse");
  assert.equal(overridden({ override: "local", catalog: "local", items: [] }), null);
  assert.equal(overridden({ override: "local", catalog: "local", items: [catalog] }), "local");
  assert.equal(overridden({ catalog: "work", items: [catalog] }), null);
});
