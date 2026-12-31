// What keeps a step or the job unfinished. A port of requiredFields,
// invalidDraft and the frame's frameCheck.
import type { Field, StepDef } from "../editor/registry.ts";
import { has } from "./can.ts";
import { duplicateRule, columnsFrom, integerFields, tokens } from "./model.ts";
import { kindText, schema } from "./kinds.ts";
import { outputsOf } from "./graph.ts";
import { takenTable } from "./owners.ts";
import { fill, t } from "./i18n.ts";
import { num } from "./values.ts";
import { state, strayName } from "./store.ts";
import type { Step } from "./types.ts";

/** Filled by editor/registry.ts. */
export const checkDefs: Partial<Record<string, Pick<StepDef, "problem" | "fields">>> = {};

export function requiredFields(n: Step): number[] {
  return ({ file: [0], db: [0], ice: [0], split: [0], embed: [0], filt: [0], join: [1],
    agg: [1], dd: [0], sql: [0], py: [0], load: n.c[1]?.[1] === "upsert" ? (n.byGroup ? [0, 2, 3] : [0, 2]) : [0] } as Record<string, number[]>)[n.t] || [];
}

export const ruleLabel = (kind: string) =>
  ({ unique: t("checksKindUnique"), min_rows: t("checksKindMinRows"), not_null: t("checksKindNotNull"), values: t("checksKindValues"), range: t("checksKindRange"), exists_in: t("checksKindExists"), search: t("checksKindSearch") } as Record<string, string>)[kind];

/** [selector, message, "number"?] of a value which cannot be saved. */
/** Whether the lower bound of "low, high" stands above the upper one. */
export function reversed(arg: string) {
  const [low = "", high = ""] = arg.split(",").map((x) => x.trim());
  if (!low || !high) return false;
  // Only two numbers or two dates say which is larger here: a run date or a text is left to the run.
  const date = /^\d{4}-\d\d-\d\d$/;
  if (date.test(low) && date.test(high)) return low > high;
  return Number(low) > Number(high);
}

export function invalidDraft(key: string, n: Step): [string, string, string?] | undefined {
  const quoted = (x: string) => {
    if (!x.includes('"')) return false;
    try { return typeof JSON.parse(x) !== "string"; } catch { return true; }
  };
  const badQuote = (text: string) => tokens(text).some(quoted);
  const badList = (text: string) => badQuote(text) || columnsFrom(text).some((x) => !x);
  const unfinished = checkDefs[n.t]?.problem?.(key, n);
  if (unfinished) return [unfinished.selector, unfinished.message];
  const taken = takenTable(n);
  if (taken) return ["#switchExisting", taken];
  for (const [i, [label, value]] of n.c.entries()) {
    const field = schema[n.t][i + 1], selector = n.t === "load" && i > 1 ? `[data-pick="${i}"]` : `[data-c="${i}"]`;
    if (!value) continue;
    if (Object.hasOwn(integerFields, field) && !(/^\d+$/.test(value) && +value >= integerFields[field]))
      return [selector, t("wholeFrom").replace("{field}", () => label).replace("{min}", String(integerFields[field])), "number"];
    if ((field === "unique" || (n.t === "load" && field === "key" && n.c[1][1] === "upsert")) && badList(value))
      return [selector, t("badString").replace("{key}", label)];
    if (field === "metrics" && !n.metricMap) {
      const names = new Set<string>();
      for (const line of value.split("\n")) {
        if (line.startsWith("  ") && names.size) continue;
        const name = line.split(":", 1)[0].trim();
        if (names.has(name)) return [selector, t("badCols")];
        names.add(name);
      }
    }
  }
  const stray = strayName(key);
  if (stray) return ['[data-c="0"]', stray];
  if (n.pendingColumns) return ["#openColumns", t("tbFixColumns")];
  for (const [i, { kind, col, arg }] of (n.rules || []).entries()) {
    const field = (role: string) => `[data-rule="${i}"][data-field="${role}"]`;
    if (!col.trim()) return [field("col"), t("requiredValue")];
    if (kind !== "not_null" && !arg.trim()) return [field("arg"), t("requiredValue")];
    if (kind === "values" && arg.split(",").every((x) => !x.trim())) return [field("arg"), t("requiredValue")];
    if (kind === "range" && reversed(arg)) return [field("arg"), t("checksReversed")];
    if (kind === "not_null" ? badList(col) : kind !== "exists_in" && badQuote(arg))
      return [field(kind === "not_null" ? "col" : "arg"), t("badString").replace("{key}", ruleLabel(kind))];
  }
}

const frameOptional: Record<string, number[]> = { file: [1, 2, 3, 4], db: [3], ice: [1], split: [1] };

function frameDefault(key: string, n: Step): Field[] {
  const at = (i: number) => `[data-c="${i}"]`;
  const field = (i: number, extra?: Partial<Field>): Field => ({ at: at(i), label: n.c[i][0], empty: !String(n.c[i][1]).trim(), ...extra });
  const problem = checkDefs[n.t]?.problem?.(key, n);
  const required = n.t === "db" ? [0] : requiredFields(n);
  // A filter has no rows while its input cannot be read: its heading still says it is required.
  const list = required.map((i) => field(i, { ...(problem && n.t !== "file" && { empty: false }), ...(n.t === "filt" && { head: "#conditions" }) }));
  for (const i of frameOptional[n.t] || []) list.push(field(i, { optional: true }));
  // Of a file only the path is required. Its header is a value to fix.
  if (problem && n.t !== "file") list.unshift({ at: problem.selector, label: n.t === "filt" ? t("condition") : kindText(n.t)[1], empty: true, message: problem.message,
    head: n.t === "filt" ? "#conditions" : undefined });
  if (n.t === "filt" && !problem) list.push({ at: '[data-cond="0"]', label: t("condition"), empty: false, head: "#conditions" });
  if (n.t === "db") {
    const empty = !n.c[1][1].trim() && !n.c[2][1].trim(), message = t("chooseDbInput");
    // One of the two is enough, so only one of them is marked: the query where it
    // is what is used, else the table.
    const query = !n.c[1][1].trim() && !!n.c[2][1].trim();
    list.push({ at: at(1), label: n.c[1][0] + " / " + n.c[2][0], empty, message, also: [at(2)], unmarked: query },
      { at: at(2), label: n.c[2][0], empty: false, message, unmarked: !query });
  }
  return list;
}

/** What keeps a step unfinished: empty required values, else a value to fix. */
export function frameCheck(key: string) {
  // Who may not change the job is told of nothing left to set, and nothing is asked about it.
  if (!has("jobs.edit")) return { fields: [], missing: [], bad: undefined, count: 0 };
  const n = state.N[key];
  const fields: Field[] = [...(checkDefs[n.t]?.fields ?? frameDefault)(key, n)];
  const needed = n.t === "join" || n.t === "union" ? 2 : Number(!!kindText(n.t)[3]);
  for (let i = state.E.filter((e) => e[1] === key).length; i < needed; i++)
    fields.unshift({ at: "#parentStep", label: t("input"), empty: true, message: t(!n.vacant ? "chooseParent" : n.vacant[0] !== null ? "joinLeftFirst" : "joinRightFirst") });
  // Of a step with several tables a line says which one it takes.
  for (const [from, to, output] of state.E) {
    const tables = to === key ? outputsOf(state.N[from]) : [];
    if (tables.length && !tables.includes(output!))
      fields.unshift({ at: "#takenTable", label: t("colTakes"), empty: true, message: fill(t("colChooseOutput"), { source: state.N[from].n }) });
  }
  if (n.placing === "?") fields.unshift({ at: "#placeStep", label: t("placeLabel"), empty: true, message: t("placeChoose") });
  if (n.raw != null) fields.push({ at: "#rawTable", label: t("rawTable"), empty: !n.raw.trim() });
  const missing = fields.filter((f) => !f.optional && f.empty);
  let bad: { at: string; message: string; number?: boolean } | undefined;
  if (!missing.length) {
    const invalid = invalidDraft(key, n), duplicate = duplicateRule(n);
    if (invalid) bad = { at: invalid[0], message: invalid[1], number: invalid[2] === "number" };
    else if (duplicate >= 0) bad = { at: `[data-rule="${duplicate}"]`, message: t("duplicateRule") };
  }
  return { fields, missing, bad, count: new Set(missing).size || (bad ? 1 : 0) };
}
export const incomplete = (key: string) => frameCheck(key).missing.length > 0;

export function frameLeft(check: ReturnType<typeof frameCheck>) {
  const text = check.missing.length
    ? check.count === 1 ? t("requiredLeftOne") : t("requiredLeft")
    : check.count === 1 ? t("fixLeftOne") : t("fixLeft");
  return fill(text, { n: num(check.count) });
}
