// Where a new step goes: between two steps which are there, or as a branch.
import { B1, edge, inputsOf, leadsTo, reach } from "./graph.ts";
import { fill, t } from "./i18n.ts";
import { kindText } from "./kinds.ts";
import { add, edit, state } from "./store.ts";
import type { Edge, Kind, Step } from "./types.ts";

/** The lines a step of this kind can stand on. A check only guards a table. */
const lines = (kind: Kind, key?: string, from?: string) =>
  state.E.filter(([a, b]) => b !== key && a !== key && (from === undefined || a === from) && state.N[a].t !== "chk" &&
    (kind !== "chk" || state.N[b].t === "load") && (key === undefined || !reach(state.E, key, a)));

/** Where a step added after this one, or on none, goes unless the user says otherwise. */
export function placeOf(kind: Kind, from?: string): { insert?: Step["insert"]; placing?: Step["placing"] } {
  if (kind === "load" || !kindText(kind)[3]) return {};
  const all = lines(kind, undefined, from);
  if (!all.length) return {};
  const placing = from === undefined ? "any" : all.length > 1 ? "?" : "free";
  if (all.length > 1) return { placing };
  const [[a, b]] = all;
  return { insert: { a, b, i: state.E.findIndex((e) => e[0] === a && e[1] === b) }, placing };
}

/** Adds a step after another, or on the only line of the job, where one is meant. */
export function addAfter(kind: Kind, x: number, y: number, from?: string) {
  const { insert, placing } = placeOf(kind, from), after = from ?? insert?.a;
  return add(kind, from === undefined && after ? state.N[after].x : x, from === undefined && after ? below(after) : y, after, insert, placing);
}
/** Under a step, clear of it. */
export const below = (key: string) => Math.max(B1 + 16, state.N[key].y + 120);

/** The words over the menu which adds a step after this one. */
export function placeTitle(from?: string) {
  const { insert } = placeOf("filt", from);
  return insert ? fill(t("placeBefore"), { name: leadsTo(state, insert.b) }) : "";
}

export interface Choice { value: string; label: string }
export function placesOf(key: string): { value: string; choices: Choice[] } | null {
  const n = state.N[key];
  if (!n?.placing) return null;
  const any = n.placing === "any", from = any ? undefined : inputsOf(state.E, key)[0];
  if (!any && from === undefined) return null;
  const all = lines(n.t, key, from), twice = (name: string) => all.filter(([, b]) => leadsTo(state, b) === name).length > 1;
  const choices = all.map(([a, b]) => {
    const name = leadsTo(state, b);
    return { value: JSON.stringify([a, b]), label: any ? fill(t("placeBetween"), { before: state.N[a].n, after: name })
      : fill(t("placeBefore"), { name: twice(name) ? `${name} (${b})` : name }) };
  });
  if (!any && all.length > 1) choices.push({ value: "all", label: t("placeAll") });
  choices.push({ value: "free", label: t(any ? "placeLater" : "placeBranch") });
  const at = n.insert;
  return { value: at ? (at.all ? "all" : JSON.stringify([at.a, at.b])) : n.placing === "?" ? "" : "free", choices };
}

export function choosePlace(key: string, value: string) {
  const n = state.N[key];
  edit(() => {
    const old = n.insert?.a;
    delete n.insert;
    if (n.placing === "?") n.placing = "free";
    if (value === "free") {
      if (n.placing === "any" && old !== undefined) state.E = state.E.filter((e) => e[0] !== old || e[1] !== key);
      return;
    }
    const [a, b]: Edge = value === "all" ? lines(n.t, key, inputsOf(state.E, key)[0])[0] : JSON.parse(value);
    n.insert = { a, b, i: state.E.findIndex((e) => e[0] === a && e[1] === b), ...(value === "all" && { all: true }) };
    const first = state.E.findIndex((e) => e[1] === key);
    const taken = state.E.find((e) => e[0] === a && e[1] === b)?.[2];
    if (first < 0) state.E.push(edge(a, key, taken));
    else if (!inputsOf(state.E, key).includes(a)) state.E[first] = edge(a, key, taken);
    if (n.t === "sql" && ["", kindText("sql")[2][0][1], "SELECT * FROM " + old].includes(n.c[0][1].trim())) n.c[0][1] = "SELECT * FROM " + a;
  });
}
