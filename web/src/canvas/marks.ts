// The one line under a card's name: what the user should know of the step now.
import { t } from "../core/i18n.ts";
import { unwired } from "../core/graph.ts";
import { numRows, stepRows } from "../core/outcome.ts";
import { state, type State } from "../core/store.ts";
import type { Step } from "../core/types.ts";
import { flow, isOld, sourceOf, stepOf } from "../flow/state.ts";
import { checksMark, laterMark, rowsMark, stepMark, tableMark } from "../flow/words.ts";

export interface Mark {
  text: string;
  tone: "plain" | "ran" | "good" | "caution" | "bad" | "old";
  /** Said in place of the text where that is short of words. */
  label?: string;
  /** How the card stands, where a preview knows better than the last run. */
  state?: "new" | "ok" | "failed";
}

/** What a run or Details said of a step, or nothing where the card says enough. */
function recordMark(key: string, n: Step): Mark | undefined {
  const r = n.record;
  if (n.t === "chk") {
    const table = state.E.find((e) => e[0] === key)?.[1];
    return checksMark(r?.checks ?? (table === undefined ? undefined : state.N[table]?.record?.checks));
  }
  if (!r || state.S[key] !== "ok") return undefined;
  const rows = stepRows(r);
  const mark = n.t === "load" ? tableMark(n.c[1][1], r) : rows == null ? undefined : rowsMark(n, rows, r.account);
  if (mark?.tone !== "plain") return mark;
  // A step which ran keeps its ✓. The card itself says how many rows it has.
  return mark.text === numRows(rows!) ? undefined : { ...mark, tone: "ran" };
}

/** What the calculation before a run said of a step. */
function flowMark(key: string, n: Step): Mark | undefined {
  const source = sourceOf(key), step = source === undefined ? undefined : stepOf(source);
  if (!step) return undefined;
  if (flow.shown && flow.progress && flow.asking === "all" && !flow.done[source!])
    return source === key && flow.progress.step === key ? { text: t("flowCalculating"), tone: "plain", state: "new" } : { text: t("flowWaits"), tone: "plain", state: "new" };
  if (flow.shown && flow.progress?.step === key) return { text: t("flowCalculating"), tone: "plain", state: "new" };
  const mark = source === key ? stepMark(n, step)
    : step.state === "ok" ? laterMark(!!step.whole)
    : step.state === "deferred" ? stepMark(n, step) : { text: t("flowBlocked"), tone: "plain" as const };
  if (!mark) return { text: "", tone: "plain", state: "new" };
  if (isOld(source!)) return { text: `${t("flowOld")} · ${mark.text}`, tone: "old", label: `${t("flowOld")} · ${mark.label ?? mark.text}`, state: "new" };
  return { ...mark, state: source !== key ? "new" : step.state === "ok" ? "ok" : step.state === "error" ? "failed" : "new" };
}

export function marksOf(s: State): Record<string, Mark> {
  const marks: Record<string, Mark> = Object.create(null);
  // Details compares with the tables, so it knows more than the calculation did.
  const before = s.flowing && s.previewGraph === null;
  for (const [key, n] of Object.entries(s.N)) {
    const mark = before ? flowMark(key, n) : recordMark(key, n);
    if (mark) marks[key] = mark;
  }
  for (const key of unwired(s)) {
    const had = marks[key];
    if (had?.tone === "bad") continue;
    const label = [t("unwired"), had && (had.label ?? had.text)].filter(Boolean).join(" · ");
    marks[key] = { text: "⚠ " + t("unwired"), tone: "caution", label, state: had?.state };
  }
  return marks;
}
