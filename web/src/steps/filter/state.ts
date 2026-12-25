// What the Filter step keeps and derives: the rows which a written condition
// stands for, the rows being edited, and what stops the step.
import { fill, t } from "../../core/i18n.ts";
import { editorRead, onStale } from "../../core/server.ts";
import { opens, redraw } from "../../core/store.ts";
import { stepParent, stepSignature, type Column } from "../../core/steps.ts";
import type { Step } from "../../core/types.ts";
import { columnKind, nameMap } from "../../core/values.ts";
import { blankRow, condComparable, condCopy, condSQL, type Row, type State } from "./logic.ts";

export type Values = {
  values: [string, number | null][]; distinct: number; blank?: number;
  complete?: boolean; deferred?: boolean; error?: string;
};
export type Count = { total?: number; kept?: number; deferred?: boolean; error?: string; at?: string };

// Answers for the current input. Keys hold every setting that produces it.
export const parsed = new Map<string, State | null | undefined>();
export const counts = new Map<string, Count>();
export const values = new Map<string, Values>();
export const columnsSeen = new Map<string, Column[]>();
export let era = 0;
onStale(() => {
  era++;
  counts.clear();
  values.clear();
  redraw();
});

// A reading which got no answer, by when it failed: asked again at the next opening.
const failed = new Map<string, number>();
function parse(step: string, sql: string, columns: Column[]) {
  const types = nameMap(columns.map((c) => [c.name, c.type]));
  const signature = JSON.stringify([sql, columns.map((c) => [c.name, c.type])]);
  if (parsed.has(signature) && (failed.get(signature) ?? opens.count) === opens.count) return parsed.get(signature);
  failed.delete(signature);
  parsed.set(signature, undefined);
  editorRead("conditions", { sql, types })
    .then((data) => {
      if (data.error) throw Error(data.error);
      const read: State | undefined = data.rows;
      if (read)
        for (const row of read.rows) {
          row.type = types[row.col];
          row.a ??= "";
          row.b ??= "";
          if (row.days != null) row.days = String(row.days);
        }
      parsed.set(signature, read || null);
    })
    .catch(() => {
      parsed.set(signature, null);
      failed.set(signature, opens.count);
    })
    .then(redraw);
}

/** The rows to show: undefined while unknown, null when rows cannot say the text. */
export function condState(step: string, n: Step, columns: Column[] | null | undefined): State | null | undefined {
  if (n.build) return n.build;
  if (!n.c[0][1]) {
    // Kept while nothing is edited, so that the rows stay the same objects.
    if (!n.opened || n.opened.sql) n.opened = { sql: "", state: { match: "all", rows: [blankRow()] } };
    return n.opened.state;
  }
  if (!columns) return;
  const read = parse(step, n.c[0][1], columns);
  if (read) n.opened = { sql: n.c[0][1], state: read };
  return read;
}

// Call before changing a row. The first change keeps what was opened.
export function condEdit(n: Step, shown: State): State {
  if (!n.build) {
    n.build = condCopy(shown);
    if (n.c[0][1]) n.build.from = { sql: n.c[0][1], state: condCopy(shown) };
  }
  return n.build;
}

// The only place a row writes SQL. Returning to the opened rows restores its text.
export function condCommit(n: Step) {
  const build: State = n.build;
  if (build.from && condComparable(build) === condComparable(build.from.state)) {
    n.c[0][1] = build.from.sql!;
    n.opened = build.from;
    delete n.build;
  } else n.c[0][1] = condSQL(build).sql;
}

const problemText = (code: string, column: string) => {
  const texts: Record<string, () => string> = {
    column: () => t("condNeedColumn"), operator: () => t("condNeedOperator"), value: () => t("condNeedValue"),
    number: () => t("condNeedNumber"), whole: () => t("condNeedWhole"), range: () => t("condOutOfRange"),
    date: () => t("condNeedDate"), pick: () => t("condNeedPick"), missing: () => t("condMissing"), days: () => t("rdNeedDays"),
  };
  return fill(texts[code](), { column });
};
export const rowMessage = (index: number, problem: string) => t("fieldRowProblem", { n: index + 1, problem });

/** What stops this filter from being saved or run, in plain words. */
export function conditionProblem(step: string, n: Step): { index: number; message: string } | undefined {
  if (n.t !== "filt" || !stepParent(step) || n.sqlMode) return;
  const message = (index: number, code: string, row: Row) => ({ index, message: rowMessage(index, problemText(code, row.col)) });
  if (!n.build) return n.c[0][1].trim() ? undefined : message(0, "column", blankRow());
  const build: State = n.build;
  const columns = columnsSeen.get(stepSignature(step));
  let problem = condSQL(build).problem;
  if (columns) {
    const index = build.rows.findIndex((r) => r.col && !columns.some((c) => c.name === r.col));
    if (index >= 0 && (!problem || index < problem.index)) problem = { index, code: "missing" };
  }
  return problem ? message(problem.index, problem.code, build.rows[problem.index]) : undefined;
}

export function opText(row: Row) {
  if (row.op === "between" && ["date", "time"].includes(columnKind(row.type))) return t("condBetweenDays");
  if (row.op === "noneof" && row.empty) return t("condNoneofDrops");
  const texts: Record<string, () => string> = {
    eq: () => t("condEq"), ne: () => t("condNe"), gt: () => t("condGt"), ge: () => t("condGe"), lt: () => t("condLt"), le: () => t("condLe"),
    between: () => t("condBetween"), on: () => t("condOn"), before: () => t("condBefore"), after: () => t("condAfter"),
    onafter: () => t("condOnafter"), onbefore: () => t("condOnbefore"), is: () => t("condIs"), isnot: () => t("condIsnot"),
    contains: () => t("condContains"), starts: () => t("condStarts"), ends: () => t("condEnds"), oneof: () => t("condOneof"),
    noneof: () => t("condNoneof"), true: () => t("condTrue"), false: () => t("condFalse"), empty: () => t("condEmpty"), notempty: () => t("condNotempty"),
  };
  return texts[row.op]?.() ?? "";
}

/** "1 · message", for the step frame. */
export const problemFor = (step: string, n: Step) => {
  const found = conditionProblem(step, n);
  return found && { selector: `[data-cond="${found.index}"],[data-f="load"]`, message: found.message };
};
