import assert from "node:assert/strict";
import { test } from "node:test";
import { pythonUses, sqlUses } from "./uses.ts";

test("a query which names a table keeps it", () => {
  for (const query of ["select * from orders", 'select * from "orders"', "SELECT * FROM Orders o", "select orders.id from x"])
    assert.ok(sqlUses(query, "orders"), query);
  for (const query of ["select * from x -- orders", "select 'orders' from x", "select orders_old from x", "select a /* orders */ from x"])
    assert.ok(!sqlUses(query, "orders"), query);
});

test("no parameter of run is left with another table or with none", () => {
  const two = ["refunds", "orders"];
  const ask = (source: string, taken: string[], input: string) => pythonUses(source, two, taken, input, input);
  // run takes both: neither may go.
  assert.equal(ask("def run(refunds, orders):\n    return refunds\n", two, "orders"), "orders");
  assert.equal(ask("def run(refunds, orders):\n    return orders\n", two, "refunds"), "refunds");
  // The last one may go once it is out of the code.
  assert.equal(ask("def run(refunds):\n    return refunds  # orders\n", ["refunds"], "orders"), "");
  assert.equal(ask("def run(refunds):\n    return orders\n", ["refunds"], "orders"), "orders");
  assert.equal(ask('def run(refunds):\n    return f"{orders}"\n', ["refunds"], "orders"), "orders");
  // The first one too, where the other keeps its own name.
  assert.equal(ask('def run(orders):\n    return orders["refunds"]\n', ["orders"], "refunds"), "");
  // Another name for the second table would now be bound to it from the first place.
  assert.equal(ask("def run(paid):\n    return paid\n", ["paid"], "refunds"), "paid");
});
