// How the preview window says what it knows of a step.
import { condWords, fileNotes, joinedWords, tidyWords, warningText } from "../canvas/words.ts";
import { frameCheck, ruleLabel } from "../core/checks.ts";
import { unwired } from "../core/graph.ts";
import { notConnected } from "../core/loose.ts";
import { takenTable } from "../core/owners.ts";
import { fill, t } from "../core/i18n.ts";
import { numRows } from "../core/outcome.ts";
import { loadWords } from "../core/session.ts";
import { state } from "../core/store.ts";
import { num, typeName } from "../core/values.ts";
import type { Step } from "../core/types.ts";
import { flow, groups, HEAD, type FlowStep, stepOf } from "./state.ts";

export interface Mark { text: string; tone: "plain" | "good" | "caution" | "bad" }
const many = (key: string, n: number) => fill(key, { n: num(n) });
const plain = (text: string): Mark => ({ text, tone: "plain" });

export function size(bytes: number) {
  const mb = bytes / 1e6;
  return mb >= 1 ? num(Math.round(mb)) + " MB" : num(Math.max(1, Math.round(bytes / 1e3))) + " KB";
}

const waits: Record<string, () => string> = {
  remote: () => t("flowRemote"), database: () => t("flowRemote"), document: () => t("flowDocument"),
  embed: () => t("flowEmbed"), format: () => t("flowFormat"), large_table: () => t("flowLargeTable"),
  part: () => fill(t("flowPartOfTable"), { n: num(HEAD) }), no_table: () => t("flowNoTable"),
  nothing_new: () => t("noNewFiles"), no_new_files: () => t("noNewFiles"), already_loaded: () => t("already_loaded"),
};
/** Why a step was not calculated. */
export const waitsFor = (why: string | undefined) => waits[why ?? ""]?.() ?? "";
const nothingNew = (why: string | undefined) => ["nothing_new", "no_new_files", "already_loaded"].includes(why!);
/** Whether reading all of the rows would say no more. */
export const settled = (why: string | undefined) => nothingNew(why) || why === "no_table";

/** Rows of a join without a match, on the side whose rows it is about, and which side that is. */
export function unmatched(how: string, account: any = {}): { left: number; right: number } {
  const left = account.unmatched_left || 0, right = account.unmatched_right || 0;
  return { left: how === "right" ? 0 : left, right: ["right", "full"].includes(how) ? right : 0 };
}
const alone = (n: Pick<Step, "t" | "c">, step: FlowStep) => {
  if (n.t !== "join") return 0;
  if (!step.whole) return step.unmatched ?? 0;
  const { left, right } = unmatched(n.c[0]?.[1] || "inner", step.account);
  return left + right;
};

/** The figure beside the name of a step. */
export function count(n: Pick<Step, "t">, step: FlowStep | undefined): string {
  if (!step) return "";
  if (n.t === "chk") return !step.checks ? "" : t(step.checks.every((c) => c.ok) ? "flowPassed" : "failed");
  if (step.state !== "ok") return "";
  if (n.t === "load") return step.after == null ? "" : numRows(step.after);
  if (step.columns_only) return "";
  return numRows((step.whole ? step.rows : step.taken) ?? 0);
}

/** What a table's rows become. Nothing is said of a table which was not compared. */
export function tableMark(step: FlowStep): Mark | undefined {
  const c = step.comparison;
  if (!c) return undefined;
  if (c.totals && c.scope !== "append" && c.before)
    return { text: `${numRows(c.before)} → ${numRows(c.incoming)}`, tone: "good" };
  const added = c.totals ? c.incoming : c.added;
  const parts = [added ? many(t("flowAdded"), added) : "", c.changed ? many(t("flowChanged"), c.changed) : "", c.removed ? many(t("flowDeleted"), c.removed) : ""].filter(Boolean);
  return parts.length ? { text: parts.join(" · "), tone: "good" } : plain(t("flowNoChange"));
}

/** The one thing to know of a step, under its name in the list. */
export function stepMark(n: Pick<Step, "t" | "c">, step: FlowStep | undefined, loose = false, key = ""): Mark | undefined {
  if (!step) return undefined;
  if (loose && step.state === "ok") return { text: t("unwired"), tone: "caution" };
  if (step.state === "unfinished" || (key && left(key))) return { text: t("flowUnfinishedMark"), tone: "caution" };
  if (step.state === "error") return { text: n.t === "chk" ? many(t("flowFailedRules"), (step.checks || []).filter((c) => !c.ok).length || 1) : step.short_error || t("failed"), tone: "bad" };
  if (step.state === "blocked") return n.t === "load" && state.N[step.by!]?.t === "chk" ? { text: t("flowStopsTable"), tone: "bad" } : plain(t("flowBlocked"));
  if (step.state === "deferred") return plain(nothingNew(step.why) ? t("noNewFiles") : step.why === "no_table" ? t("flowNotChecked") : step.why === "part" || step.why === "large_table" ? t("flowNeedsAll") : t("flowNotRead"));
  if (n.t === "load") return tableMark(step);
  const a = step.account || {};
  if (n.t === "join") {
    const more = Math.max(a.added_left || 0, a.added_right || 0);
    if (more) return { text: many(t("flowMultiplied"), more), tone: "caution" };
    if (alone(n, step)) return { text: many(t("flowUnmatched"), alone(n, step)), tone: "caution" };
  }
  if (step.whole && n.t === "filt" && a.removed) return plain(many(t("flowRemoved"), a.removed));
  if (step.whole && n.t === "dd" && a.duplicates_removed) return plain(many(t("flowDuplicates"), a.duplicates_removed));
  if (step.whole) return undefined;
  if (step.bytes) return plain(fill(t("flowHeadSize"), { size: size(step.bytes), n: num(HEAD) }));
  return plain(t(step.columns_only ? "flowColumnsOnly" : "flowPart"));
}

/** What a step does, in one line. */
export function describe(key: string): string {
  const n = state.N[key], values = n.c.map((f) => f[1]);
  const inputs = state.E.filter((e) => e[1] === key).map((e) => state.N[e[0]].n);
  switch (n.t) {
    case "db": return [values[0], values[1] || values[2]].filter(Boolean).join(" · ");
    case "filt": return values[0] ? fill(t("flowDoesFilter"), { condition: condWords(values[0]) }) : "";
    case "cols": return tidyWords(n as any);
    case "py": return values[0];
    case "union": return fill(t("flowDoesUnion"), { names: inputs.join(", ") });
    case "join": {
      const pairs = joinedWords(n.pairs ?? [[values[1], values[1]]]);
      return pairs && inputs[1] ? fill(t("flowDoesJoin"), { key: pairs, name: inputs[1] }) : "";
    }
    case "agg": return fill(t(values[0] ? "flowDoesGroup" : "flowDoesSum"), { group: values[0], metrics: values[1].split("\n").map((x) => x.trim()).filter(Boolean).join(", ") });
    case "dd": return values[0] ? fill(t("flowDoesDedupe"), { key: values[0] }) : t("helpDdStep");
    case "split": return fill(t("cardChars"), { count: values[0] });
    case "embed": return t("helpEmbedStep");
    case "chk": return rules(n).join(" · ");
    case "load": {
      const step = stepOf(key), day = step?.day;
      const does = loadWords(n) + ".";
      if (day) return does + " " + fill(t("flowDay"), { date: day.date, now: numRows(day.now), after: numRows(day.after) });
      if (step?.new_table) return does + " " + fill(t("flowNewTable"), { after: numRows(step.after ?? 0) });
      return step?.after == null || step.current == null ? does : does + " " + fill(t("flowBecomes"), { now: numRows(step.current), after: numRows(step.after) });
    }
    default: return values[0];
  }
}
function rules(n: Step): string[] {
  const [unique, least] = n.c.map((f) => f[1]);
  return [
    unique && `${ruleLabel("unique")} ${unique}`,
    least && `${ruleLabel("min_rows")} ${least}`,
    ...(n.rules || []).map((r: any) => [ruleLabel(r.kind), r.col, r.arg].filter(Boolean).join(" ")),
    n.search && ruleLabel("search"),
  ].filter(Boolean) as string[];
}

/** What is left to set in a step, if anything. */
export function left(key: string): string {
  const { missing, bad, count } = frameCheck(key), first = missing.find((field) => field.message) ?? missing[0];
  if (!count) return "";
  return (first ? first.message || fill(t("emptyField"), { field: first.label }) : bad?.message) || t("requiredValue");
}

/** What the load will change in the columns of an existing table, in one sentence. */
export function columnNews(step: FlowStep): string {
  const added = step.new_columns || [], widened = step.widened_columns || [], empty = step.empty_columns || [];
  const rows = step.empty_rows;
  const said = [
    added.length ? fill(t(added.length === 1 ? "ncNew" : "ncNewMany"), { columns: added.map((c) => `${c.name} (${typeName(c.type)})`).join(", ") }) : "",
    rows ? fill(t(rows === 1 ? "ncEarlierOne" : "ncEarlier"), { rows: num(rows) }) : "",
    ...widened.map((c) => fill(t("ncWidened"), { column: c.column, before: typeName(c.before), after: typeName(c.after) })),
    empty.length ? fill(t("emptyColumnsAhead"), { columns: empty.join(", ") }) : "",
  ].filter(Boolean);
  return said.length ? said.join(". ") + "." : "";
}

/** One thing to look at before a run, and where it is seen. */
export interface Alert { text: string; tone: "bad" | "caution"; step?: string; view?: string }

export function alerts(): Alert[] {
  const bad: Alert[] = flow.errors.map((text) => ({ text, tone: "bad" }));
  const caution: Alert[] = [];
  const loose = new Set(unwired(state));
  // What has to be connected, or finished, before anything is written.
  for (const [key, n] of Object.entries(state.N)) {
    if (n.insert) bad.push({ text: fill(t("stepInserting"), { name: n.n }), tone: "bad", step: key });
    const taken = takenTable(n);
    if (taken) bad.push({ text: taken, tone: "bad", step: key });
  }
  for (const { key, check } of notConnected(state, state.baseline)) {
    bad.push({ text: fill(t(check ? "checkAside" : "stepAside"), { name: state.N[key].n }), tone: "bad", step: key });
    loose.delete(key);
  }
  for (const key of groups().flatMap((group) => group.keys)) {
    const n = state.N[key], step = stepOf(key), name = n.n;
    if (!step) continue;
    const views = Object.keys(step.views || {}), a = step.account || {};
    const lacks = left(key);
    if (lacks || step.state === "unfinished") {
      caution.push({ text: `${name} · ${lacks || t("flowUnfinished")}`, tone: "caution", step: key });
      continue;
    }
    if (step.state === "error") bad.push({ text: `${name} · ${step.error}`, tone: "bad", step: key, view: views.includes("failed") ? "failed" : undefined });
    if (n.t === "join" && step.state === "ok") {
      const more = Math.max(a.added_left || 0, a.added_right || 0), lonely = alone(n, step);
      const drops = (n.c[0]?.[1] || "inner") === "inner";
      if (more) caution.push({ text: fill(t("flowAlertMore"), { name, n: num(more) }), tone: "caution", step: key, view: "rows" });
      if (lonely) caution.push({
        text: step.whole ? fill(t(drops ? "flowAlertDropped" : "flowAlertUnmatched"), { name, n: num(lonely) }) : fill(t("flowAlertHead"), { name, n: num(HEAD), m: num(lonely) }),
        tone: "caution", step: key, view: views.find((v) => v.startsWith("unmatched")),
      });
    }
    const news = n.t === "load" && step.state === "ok" ? columnNews(step) : "";
    if (news) caution.push({ text: `${name} · ${news}`, tone: "caution", step: key });
    for (const w of a.warnings || [])
      if (!["dropped", "multiplied"].includes(w.kind)) caution.push({ text: `${name} · ${warningText(a, w)}`, tone: "caution", step: key });
    for (const note of fileNotes(a, key)) caution.push({ text: `${name} · ${note}`, tone: "caution", step: key });
    if (step.comparison?.warning && step.state === "ok") caution.push({ text: `${name} · ${step.comparison.warning}`, tone: "caution", step: key });
    if (step.repeated) caution.push({ text: `${name} · ${t("previewRepeated")}`, tone: "caution", step: key });
    const lost = step.documents?.unreadable || step.unreadable?.length;
    if (lost) caution.push({ text: `${name} · ${fill(t("docLeftOut"), { count: num(lost) })}`, tone: "caution", step: key, view: "documents" });
    if (loose.has(key)) caution.push({ text: `${name} · ${t("unwired")}`, tone: "caution", step: key });
  }
  return [...bad, ...caution];
}
