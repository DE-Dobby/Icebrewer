import assert from "node:assert/strict";
import { test } from "node:test";
import { counts, formProblem, rowProblem, names, tidyBlankForm, tidyFormSQL as write, tidyIceberg, tidyParse, tidySame, use } from "./logic.ts";

const kinds: Record<string, string> = { int32: "int", int64: "int", string: "text", date32: "date" };
use({
  columnKind: (t) => kinds[t] ?? "other",
  sqlName: (n) => `"${n}"`,
  sqlString: (v) => `'${String(v).replaceAll("'", "''")}'`,
  condDay: (v) => ({ sql: `DATE '${v}'` }),
  condNumber: (v) => ({ sql: v }),
  condSQL: () => ({ sql: '"a" > 1' }),
  blankRow: () => ({ col: "", type: "", op: "", a: "", b: "" }),
});
const tidyFormSQL = (form: object, columns: object) => write(form, columns, false) as { sql?: string; problem?: string };
const columns = [{ name: "a", type: "int32" }, { name: "b", type: "int32" }, { name: "s", type: "string" }];

test("SQL is compared by its tokens", () => {
  assert.ok(tidySame("a+b", '"a" + "b"'));
  assert.equal(tidySame("a -- x", "a"), false);
  assert.equal(tidyIceberg("uint32"), "long");
});
test("a form writes SQL and reads it back", () => {
  const form = { ...tidyBlankForm("math"), a: "a", op: "/", bk: "col", b: "b" };
  const made = tidyFormSQL(form, columns);
  assert.equal(made.sql, 'CAST("a" AS DOUBLE) / nullif("b", 0)');
  assert.deepEqual(tidyParse(made.sql!, columns)!.kind, "math");
  assert.equal(tidyFormSQL({ ...form, bk: "num", b: "0" }, columns).problem, "zero");
  assert.equal(tidyParse("abs(a)", columns), null);
});
test("rows and names", () => {
  const build = { edits: [{ from: "a", name: "B", type: "" }], add: [] };
  assert.equal(rowProblem(build.edits[0], names(build, columns), columns)!.code, "duplicate");
  assert.equal(rowProblem({ from: "x", name: "x", type: "" }, new Map(), columns)!.code, "gone");
  assert.deepEqual(counts(build), { renamed: 1, retyped: 0, left: 0, added: 0 });
  assert.equal(formProblem({ edits: [], add: [], form: { ...tidyBlankForm(), name: "A" } }, columns), "duplicate");
});
