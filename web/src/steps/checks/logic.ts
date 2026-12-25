// The rules of the Check step, without the page. Rules live where they always
// did: n.c[0] is unique, n.c[1] is min_rows and n.rules the rest.
import { fill, t } from "../../core/i18n.ts";
import { columnsFrom, columnText, literal, plainText, tokens } from "../../core/model.ts";
import { num } from "../../core/values.ts";
import type { Rule, Step } from "../../core/types.ts";

export const kinds = ["unique", "not_null", "values", "range", "exists_in", "min_rows", "search"] as const;
export type RuleKind = (typeof kinds)[number];
export interface Line { id: string; kind: RuleKind; columns: any[]; arg: string; index?: number; at?: number; pending?: boolean }

export const kindName = (kind: RuleKind): string => ({
  unique: t("checksKindUnique"), not_null: t("checksKindNotNull"), values: t("checksKindValues"), range: t("checksKindRange"),
  exists_in: t("checksKindExists"), min_rows: t("checksKindMinRows"), search: t("checksKindSearch"),
})[kind];
export const kindHint = (kind: RuleKind): string => ({
  unique: t("checksHintUnique"), not_null: t("checksHintNotNull"), values: t("checksHintValues"), range: t("checksHintRange"),
  exists_in: t("checksHintExists"), min_rows: t("checksHintMinRows"), search: t("checksHintSearch"),
})[kind];
export const consequence = (kind: RuleKind): string => ({
  unique: t("checksElseUnique"), not_null: t("checksElseNotNull"), values: t("checksElseValues"), range: t("checksElseRange"),
  exists_in: t("checksElseExists"), min_rows: t("checksElseMinRows"), search: t("checksElseSearch"),
})[kind];

// A saved minimum arrives as a number, a typed one as text.
export const minimum = (n: Step) => String(n.c[1][1] ?? "");
// Separators may be typed. The job holds plain numbers, the field keeps the text.
export const plainNumber = (text: string) => (/^-?\d{1,3}(,\d{3})+(\.\d*)?$/.test(text) ? text.replaceAll(",", "") : text);
// Any other comma would split the pair of bounds.
export const bound = (text: string) => {
  const plain = plainNumber(text.trim());
  return plain.includes(",") ? JSON.stringify(plain) : plain;
};
export const shown = (typed: string | undefined, value: string, encode: (text: string) => string) =>
  typed !== undefined && encode(typed) === value ? typed : value;
export const names = (text: string): string[] => columnsFrom(text).filter((x) => typeof x === "string" && x);
export const argList = (arg: string): any[] =>
  arg.trim() ? tokens(arg).map(literal).map((v) => v?.invalidQuote ?? v?.number ?? v) : [];
// A text value that would be read as a number, or that holds a comma, is quoted.
export const encode = (value: unknown, text: boolean) =>
  !text ? String(value) : plainText(value as string) ? (value as string) : JSON.stringify(value);
export function bounds(arg: string): [string, string] {
  const parts = arg.trim() ? tokens(arg) : [];
  const at = (i: number) => (parts[i] === undefined || parts[i] === "null" ? "" : parts[i]);
  return [at(0), at(1)];
}
export const writeBounds = (pair: string[]) =>
  pair[0] === "" && pair[1] === "" ? "" : pair.map((x) => (x === "" ? "null" : x)).join(", ");

// One entry per line of the list. A not_null row may hold several columns.
export function lines(n: Step): Line[] {
  const found: Line[] = [];
  if (n.c[0][1].trim()) found.push({ id: "unique", kind: "unique", columns: names(n.c[0][1]), arg: "" });
  (n.rules || []).forEach((rule, index) => {
    if (rule.kind !== "not_null") {
      found.push({ id: rule.kind + ":" + index, kind: rule.kind as RuleKind, index, columns: rule.col ? [rule.col] : [], arg: rule.arg });
      return;
    }
    const columns = rule.col.trim() ? names(rule.col) : [];
    if (!columns.length) found.push({ id: "not_null:" + index, kind: "not_null", index, columns: [], arg: "" });
    for (const [at, name] of columns.entries())
      found.push({ id: "not_null:" + index + ":" + at, kind: "not_null", index, at, columns: [name], arg: "" });
  });
  if (minimum(n).trim()) found.push({ id: "min_rows", kind: "min_rows", columns: [], arg: minimum(n) });
  if (n.search) found.push({ id: "search", kind: "search", columns: [], arg: "" });
  return found;
}

export function words(line: Pick<Line, "kind" | "columns" | "arg">): string {
  const column = line.columns[0];
  if (line.kind === "search") return kindName("search");
  if (!column && line.kind !== "min_rows" && line.kind !== "unique") return fill(t("checksUnfinished"), { kind: kindName(line.kind) });
  switch (line.kind) {
    case "unique":
      return line.columns.length > 1
        ? fill(t("checksLineUniqueSet"), { columns: line.columns.join(" + ") })
        : fill(t("checksLineUnique"), { column: column ?? "" });
    case "not_null": return fill(t("checksLineNotNull"), { column });
    case "min_rows": return fill(t("checksLineMinRows"), { n: /^\d+$/.test(line.arg) ? num(line.arg) : line.arg });
    case "exists_in":
      return fill(line.arg.trim() ? t("checksLineExists") : t("checksUnfinishedOf"), { column, ref: line.arg, kind: kindName("exists_in") });
    case "values": {
      const values = argList(line.arg);
      if (!values.length) return fill(t("checksUnfinishedOf"), { column, kind: kindName("values") });
      const first = values.slice(0, 3).map((v) => (v === "" ? t("checksEmptyText") : String(v))).join(", ");
      return fill(values.length > 3 ? t("checksLineValuesMore") : t("checksLineValues"), { column, values: first, n: num(values.length) });
    }
    case "range": {
      const [low, high] = bounds(line.arg);
      if (low === "" && high === "") return fill(t("checksUnfinishedOf"), { column, kind: kindName("range") });
      const text = low !== "" && high !== "" ? t("checksLineRange") : low !== "" ? t("checksLineAtLeast") : t("checksLineAtMost");
      // A bound is a data value, such as a year: shown without separators.
      return fill(text, { column, low, high });
    }
  }
}

/** The rows which the engine can read: unfinished ones are left out. */
export const finished = (rules: Rule[] = []) =>
  rules.filter(({ kind, col, arg }) => col.trim() && (kind === "not_null"
    ? columnsFrom(col).every((x) => typeof x === "string" && x)
    : arg.trim() && (kind === "exists_in" || !tokens(arg).map(literal).some((v) => v?.invalidQuote !== undefined))));

export function example(value: unknown): string {
  if (value === undefined || value === null) return "";
  const show = (v: unknown) =>
    v === null ? "NULL" : v === "" ? t("checksEmptyText") : typeof v === "object" ? JSON.stringify(v) : String(v);
  return Array.isArray(value) ? value.map(show).join(", ") : show(value);
}

/** The engine's result for one line. */
export function resultOf(results: any[] | undefined, line: Line) {
  const column = line.kind === "unique" ? line.columns : line.columns[0];
  return results?.find((r) => r.kind === line.kind &&
    (line.kind === "min_rows" || JSON.stringify([].concat(r.column)) === JSON.stringify([].concat(column as any))));
}

// The rules here read only the new rows. The last run also compared them with
// the table, so a rule can pass here and still have stopped that run.
export const clashes = (n: Step | undefined, kind: string, columns: unknown[]) =>
  !!n?.record?.checks?.some((c: any) => !c.ok && c.existing > 0 && c.rule === kind && String(c.columns) === String(columns));

export const searchRecord = (n: Step) => n.record?.checks?.find((c: any) => c.rule === "search" && c.found !== undefined);

export function removeLine(n: Step, line: Line) {
  if (line.kind === "unique") n.c[0][1] = "";
  else if (line.kind === "min_rows") n.c[1][1] = "";
  else if (line.kind === "search") delete n.search;
  else {
    const rule = n.rules[line.index!];
    const columns = line.kind === "not_null" ? names(rule.col) : [];
    if (columns.length > 1) {
      columns.splice(line.at!, 1);
      rule.col = columnText(columns);
    } else n.rules.splice(line.index!, 1);
  }
}

/** The suggestions which no line says already. */
export const unsaid = (suggestions: any[], said: Line[]) =>
  suggestions.filter((s) => !said.some((l) => l.kind === s.kind &&
    (s.kind === "min_rows" || s.kind === "unique" || l.columns[0] === ([] as any[]).concat(s.column)[0])));
