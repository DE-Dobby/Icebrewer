// What Aggregate and Remove duplicates keep between draws, and their checks.
import { flushSync } from "react-dom";
import { fill, t } from "../../core/i18n";
import { columnsFrom } from "../../core/model";
import { stepParent, stepSignature, type Column } from "../../core/steps";
import { redraw } from "../../core/store";
import type { Step } from "../../core/types";
import { columnKind, sqlBare, sqlName } from "../../core/values";
import { sumProblem, sumRead, use } from "./model.ts";
import { sumProblems } from "./words.ts";

// The words which DataFusion reads as something else without quotes.
const sqlWords = { has: (word: string) => !sqlBare(word) && /^[a-z_][a-z0-9_]*$/.test(word) } as Set<string>;
use({ columnKind, sqlName, sqlBare, sqlWords });

export const open = { current: null as null | { id: string; node: string; search?: string } };
export const refused = { current: null as string | null };
export const opened = new WeakMap<Step, any>();
/** The columns each input was last drawn with. */
/** Whether the last change of the settings was typed. */
export const wait = { typing: false };
export const seen = new Map<string, Column[] | null>();

/** Draws at once, so that the focus can be set right after. */
export const render = () => flushSync(redraw);
export const focus = (id: string) =>
  document.querySelector<HTMLElement>(`#summaryStep [data-f="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });

export const copy = <T>(value: T): T => (value === undefined ? value : JSON.parse(JSON.stringify(value)));
export const keys = (n: Step) =>
  n.c[0][1].trim() ? (columnsFrom(n.c[0][1]).filter((v) => typeof v === "string" && v) as string[]) : [];
export const keepMode = (n: Step): string => n.build?.keep || (n.keep ? Object.keys(n.keep)[0] : "any");
export const keepColumn = (n: Step): string => (n.keep ? (Object.values(n.keep)[0] as string) : "");

export function message(found: { part: string; index: number; code: string; row: any }) {
  const text = fill(sumProblems()[found.code], { column: found.row.col, name: found.row.name });
  if (found.part === "add") return text;
  return fill(found.part === "g" ? t("summaryGroupProblem") : t("summaryCalcProblem"), { n: found.index + 1, problem: text });
}

export function aggProblem(key: string, n: Step) {
  if (!stepParent(key)) return;
  const columns = seen.get(stepSignature(key));
  const rows: any = n.build || (columns && sumRead(n, columns));
  if (!rows) return;
  // Settings that were never edited stay as they are.
  if (!n.build)
    return rows.calcs.length
      ? undefined
      : { selector: '[data-problem="add0"]', message: message({ part: "add", index: 0, code: "none", row: {} }) };
  const found: any = sumProblem(rows, columns);
  return found && { selector: `[data-problem="${found.part}${found.index}"]`, message: message(found) };
}

export function dedupeProblem(key: string, n: Step) {
  if (!stepParent(key)) return;
  const names = seen.get(stepSignature(key))?.map((c) => c.name);
  if (!keys(n).length) return { selector: '[data-problem="key"]', message: t("summaryNeedKey") };
  const gone = names && keys(n).find((k) => !names.includes(k));
  if (gone !== undefined) return { selector: '[data-problem="key"]', message: t("summaryMissing", { column: gone }) };
  if (n.build?.keep) return { selector: '[data-problem="by"]', message: t("summaryNeedBy") };
  if (n.keep && names && !names.includes(keepColumn(n)))
    return { selector: '[data-problem="by"]', message: t("summaryMissing", { column: keepColumn(n) }) };
}

