// What the panel shows and what was asked about its rules. Nothing here is part
// of the job.
import { ruleLabel } from "../../core/checks";
import { reach } from "../../core/graph";
import { fill, t } from "../../core/i18n";
import { columnsFrom, duplicateRule, literal, tokens } from "../../core/model";
import { editorRead, onStale } from "../../core/server";
import { stepSignature } from "../../core/steps";
import { opens, redraw, serialize, state } from "../../core/store";
import type { Field } from "../../editor/registry";
import type { Step } from "../../core/types";
import { finished, kindName, kinds, lines, minimum, names, searchRecord, type RuleKind } from "./logic";

export const view = {
  key: null as string | null, open: null as string | null, menu: false, note: "", picker: false, search: "",
  typing: false, valueSearch: "", table: undefined as string | undefined, all: false, shown: null as unknown,
};

export function close() {
  Object.assign(view, { open: null, picker: false, search: "", note: "", typing: false, valueSearch: "", table: undefined });
}
export function open(id: string, note = "") {
  close();
  view.open = id;
  view.menu = false;
  view.note = note;
}
/** A panel shown for another step starts closed. */
export function enter(key: string) {
  if (view.key === key) return;
  Object.assign(view, { key, shown: null, all: false, menu: false });
  close();
}

// Fixing a failed run opens the rule that broke.
export function reveal(key: string, check: { rule: string; columns?: string[] }) {
  enter(key);
  const line = lines(state.N[key]).find((l) => l.kind === check.rule &&
    (l.kind === "min_rows" || l.kind === "unique" || !check.columns?.length || check.columns.includes(l.columns[0])));
  if (line) open(line.id);
  else if (check.rule === "unique" || check.rule === "min_rows") open(check.rule);
  redraw();
}

export interface Answer { loading: boolean; data?: any; at?: number }
export const answers = new Map<string, Answer>();
export const tables: { list: Answer | null } = { list: null };
/** A read which failed is asked again at the next opening. */
export const spent = (answer: Answer) => !answer.loading && !!answer.data?.error && answer.at !== opens.count;
onStale(() => {
  answers.clear();
  tables.list = null;
  redraw();
});

export const searchKey = (questions: string, top: number) => JSON.stringify(["search", questions, top]);
/** A list tried elsewhere (the kept questions), so that the check shows it without a second try. */
export const putSearch = (questions: string, data: unknown) =>
  void answers.set(searchKey(questions, 3), { loading: false, data });
export function openSearch(key: string) {
  enter(key);
  open("search");
  redraw();
}

// The graph as the engine can read it: unfinished rows are left out.
function graph(key: string) {
  const n = state.N[key], rules = finished(n.rules);
  state.N[key] = { ...n, rules };
  let steps: Record<string, any>;
  try {
    steps = serialize();
  } finally {
    state.N[key] = n;
  }
  const s = steps[key];
  // A search check is tried by its own button, not with the rules.
  delete s.search;
  if (typeof s.min_rows === "object") delete s.min_rows;
  if (s.unique !== undefined && !names(n.c[0][1]).length) delete s.unique;
  return steps;
}
const rulesOf = (step: any) => {
  const { x, y, name, ...rules } = step;
  return rules;
};

// Answers belong to the exact input and rules that asked for them.
export function ask(key: string, want: "rules" | "suggest", load = false): Answer & { empty?: boolean } {
  const steps = graph(key);
  const rules = rulesOf(steps[key]);
  if (want === "rules" && !kinds.some((kind) => rules[kind] !== undefined)) return { loading: false, empty: true };
  const signature = JSON.stringify([want, stepSignature(key), want === "rules" ? rules : null]);
  const known = answers.get(signature);
  if (known && !spent(known) && !(load && known.data?.deferred)) return known;
  const answer: Answer = { loading: true, at: opens.count };
  answers.set(signature, answer);
  setTimeout(async () => {
    if (answers.get(signature) !== answer) return;
    // Still the same input and rules after the pause for typing.
    if (!state.N[key] || JSON.stringify([want, stepSignature(key), want === "rules" ? rulesOf(graph(key)[key]) : null]) !== signature) {
      answers.delete(signature);
      return;
    }
    answer.data = await editorRead("step", {
      job: state.job, revision: state.revision, steps, key, want, ...(load ? { load: true } : {}),
    }).catch((e) => ({ error: e.message }));
    answer.loading = false;
    if (answers.get(signature) === answer) redraw();
  }, load ? 0 : 350);
  return answer;
}

export function problem(key: string, n: Step) {
  const show = (id: string, f: string, message: string) => {
    Object.assign(view, { key, open: id, menu: false, picker: false, note: "" });
    return { selector: `[data-f="${f}"]`, message };
  };
  const again = duplicateRule(n);
  if (again >= 0) {
    const id = n.rules[again].kind + ":" + again;
    return show(id, "checks:line:" + id, t("duplicateRule"));
  }
  if (n.c[0][1].trim() && columnsFrom(n.c[0][1]).some((x) => typeof x !== "string" || !x))
    return show("unique", "checks:col:unique", t("badString").replace("{key}", ruleLabel("unique")));
  for (const [i, { kind, col, arg }] of (n.rules || []).entries()) {
    const id = kind + ":" + i + (kind === "not_null" && col.trim() ? ":0" : "");
    if (!col.trim()) return show(id, "checks:col:" + i, t("checksNeedColumn"));
    if (kind !== "not_null" && (!arg.trim() || (kind !== "exists_in" && tokens(arg).map(literal).some((v) => v?.invalidQuote !== undefined))))
      return show(id, kind === "values" ? "checks:typed" : "checks:arg:" + i,
        fill(t("checksNeedValue"), { rule: kindName(kind as RuleKind) }));
  }
  if (minimum(n) && !/^\d+$/.test(minimum(n))) return show("min_rows", "checks:min", t("badMin"));
  if (n.search && !n.search.questions) return show("search", "checks:questions", t("checksNeedQuestions"));
  if (n.search && !/^\d+$/.test(n.search.min)) return show("search", "checks:found", t("checksNeedMin"));
  if (!n.c[0][1].trim() && !minimum(n).trim() && !n.search && !(n.rules || []).length)
    return { selector: '[data-f="checks:add"]', message: t("checksNone") };
}

export function fields(_key: string, n: Step): Field[] {
  // Only the open rule has fields on screen; a closed one is marked on its line.
  const at = (kind: string, index: number, field: string) =>
    view.open?.startsWith(kind + ":" + index)
      ? `[data-rule="${index}"][data-field="${field}"]`
      : `[data-f^="checks:line:${kind}:${index}"]`;
  const list: Field[] = [{
    at: '[data-f="checks:add"]', label: t("checksTitle"), message: t("checksNone"), tag: "#checksHeading",
    empty: !n.c[0][1].trim() && !minimum(n).trim() && !n.search && !(n.rules || []).length,
  }];
  (n.rules || []).forEach((rule, i) => {
    for (const part of rule.kind === "not_null" ? (["col"] as const) : (["col", "arg"] as const))
      list.push({
        at: at(rule.kind, i, part), label: kindName(rule.kind as RuleKind), empty: !rule[part].trim(),
        message: part === "col" ? t("checksNeedColumn") : fill(t("checksNeedValue"), { rule: kindName(rule.kind as RuleKind) }),
      });
  });
  return list;
}

/** A search check can be made where the input has been turned into vectors. */
export const searchable = (key: string) => Object.keys(state.N).some((k) => state.N[k].t === "embed" && reach(state.E, k, key));
export const tableBelow = (key: string) => Object.keys(state.N).find((k) => state.N[k].t === "load" && reach(state.E, key, k));
export const lastSearch = (n: Step) => {
  const tried = answers.get(searchKey(n.search.questions, n.search.top))?.data;
  return tried && !tried.error ? tried : searchRecord(n);
};
