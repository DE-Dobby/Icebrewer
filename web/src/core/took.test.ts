import assert from "node:assert/strict";
import test from "node:test";
import { useStrings } from "./i18n.ts";
import { took } from "./took.ts";

useStrings({ sec: "s", tookMinutes: "{m}m {s}s", tookHours: "{h}h {m}m" } as Record<string, string>);

test("from a minute on a time is said in minutes", () => {
  assert.equal(took(4.123), "4.12s");
  assert.equal(took(187.03), "3m 7s");
  assert.equal(took(59.7), "1m 0s");
  assert.equal(took(3720), "1h 2m");
});
