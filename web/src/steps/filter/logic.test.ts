import assert from "node:assert/strict";
import { test } from "node:test";
import { blankRow, condSQL, condWords, rdShift } from "./logic.ts";

const row = (more: object) => ({ ...blankRow(), ...more });
const sql = (...rows: ReturnType<typeof row>[]) => condSQL({ match: "all", rows });

test("rows become SQL", () => {
  assert.equal(sql(row({ col: "n", type: "int64", op: "gt", a: "1,000" })).sql, '"n" > 1000');
  assert.equal(sql(row({ col: "s", type: "string", op: "noneof", list: ["a'b"] })).sql, `("s" NOT IN ('a''b') OR "s" IS NULL)`);
  assert.equal(sql(row({ col: "d", type: "date32[day]", op: "on", rel: "last", days: "7" })).sql, '"d" BETWEEN $run_date - INTERVAL \'6 DAY\' AND $run_date');
  assert.deepEqual(sql(row({ col: "n", type: "int64", op: "eq", a: "x" })).problem, { index: 0, code: "whole" });
});
test("the run date in words", () => {
  const say = { month: "month", runDate: "R", lastDays: (n: number) => n + " days" };
  assert.equal(condWords('"d" = $run_date', say), "d = R");
  assert.equal(condWords('"d" BETWEEN $run_date - INTERVAL \'6 DAY\' AND $run_date', say), "d: 7 days");
  assert.equal(rdShift("2026-03-01", -1), "2026-02-28");
});
