// What the Tidy panel derives from the job: the edits, what stops the step and
// the line which sums it up.
import { t } from "../../core/i18n.ts";
import { editorRead, onStale } from "../../core/server.ts";
import { redraw, serialize, state } from "../../core/store.ts";
import { stepInfo, stepParent, stepSignature, type Column } from "../../core/steps.ts";
import type { Step } from "../../core/types.ts";
import { columnKind, num, sqlName, sqlString } from "../../core/values.ts";
import { blankRow, condDay, condNumber, condSQL } from "../filter/logic.ts";
import type { Added, FormState } from "./Form";
import { counts, names, rowProblem, changed, use } from "./logic.ts";
import type { Edit, Failure } from "./Table";

use({ columnKind, sqlName, sqlString, condDay, condNumber, condSQL: condSQL as never, blankRow: blankRow as never });

export type Build = { edits: Edit[]; add: Added[]; form?: FormState };
export type Data = Failure & { deferred?: boolean; rows_out?: number; columns?: { name: string }[]; partial?: boolean; sample?: unknown[] };

// Drawing a step must not change it, or undo records the drawing.
export const build = (n: Step): Build => n.build || { edits: [], add: [] };
// To change, from what the user does.
export const keep = (n: Step): Build => (n.build ??= { edits: [], add: [] });

export const effects = new Map<string, Data>(), samples = new Map<string, Data>();
/** Goes up when files may have changed: a read asked before is not kept. */
export let era = 0;
onStale(() => {
  era++;
  effects.clear();
  samples.clear();
  redraw();
});

/** Columns of the input as far as they are known, or null. */
export const columnsOf = (step: string): Column[] | null => (stepParent(step) ? stepInfo(step).columns : null);

export function problem(step: string, n: Step): { selector: string; message: string } | undefined {
  const made = build(n), columns = columnsOf(step), used = names(made, columns);
  for (const edit of made.edits) {
    const found = rowProblem(edit, used, columns);
    if (found) return { selector: `[data-f="${CSS.escape(found.focus + ":" + edit.from)}"]`, message: `${edit.from}: ${rowMessageOf(found.code, edit.from)}` };
  }
  // A passing column can collide too, by case.
  const bad = made.add.findIndex((c) => used.get(c.name.toLowerCase())! > 1);
  if (bad >= 0) return { selector: `[data-f="edit:${bad}"]`, message: `${made.add[bad].name}: ${t("tidyDuplicate")}` };
  if (!made.add.length && !made.edits.some((e) => changed(e) || e.listed)) return { selector: '[data-f="new"]', message: t("tidyNothing") };
}
export const rowMessageOf = (code: string, column: string) =>
  code === "gone" ? t("tidyGone", { column })
  : code === "name" ? t("tidyNeedName")
  : code === "duplicate" ? t("tidyDuplicate")
  : t("tidyBadDecimal");

/** What the step frame and Finish see: an open form is not part of the step yet. */
export function stepProblem(step: string, n: Step) {
  if (!stepParent(step)) return;
  if (build(n).form) return { selector: '[data-f="form:name"]', message: t("tidyFinishForm") };
  return problem(step, n);
}

export function summary(n: Step) {
  const count = counts(build(n));
  const parts = [
    count.renamed && t("tidyRenamed", { n: num(count.renamed) }),
    count.retyped && t("tidyRetyped", { n: num(count.retyped) }),
    count.left && t("tidyLeft", { n: num(count.left) }),
    count.added && t("tidyAdded", { n: num(count.added) }),
  ].filter(Boolean);
  return parts.join(", ") || t("tidyUnchanged");
}

export const effectKey = (step: string) => {
  const { columns, skip } = serialize()[step];
  return JSON.stringify([stepSignature(step), columns, skip]);
};
export const ask = (step: string, steps: unknown, load: boolean) =>
  editorRead<Data>("step", { job: state.job, revision: state.revision, steps, key: step, want: "effect", load }).catch((e) => ({ error: (e as Error).message }) as Data);
