// What a try's error means, said only where its kind and the values prove it.
// Anything else stays as Python said it.
import { near } from "../sql/logic.ts";

export type Failed = {
  error: string; line?: number; type?: string; missing?: string; locals?: Record<string, unknown>;
  returned?: string; missing_column?: string; output?: string;
};
/** An input table, by the name the code knows it by. */
export type Given = { name: string; columns: string[] };
/** Text to put in place of the code from `start` to `end`, and its line as it then reads. */
export type Fix = { start: number; end: number; text: string; shown: string };
export type Explained =
  | { kind: "column"; column: string; near: string | null; has: string[]; fix?: Fix }
  | { kind: "empty"; variable?: string; table?: string; column?: string; fix?: Fix }
  | { kind: "package"; name: string }
  | { kind: "nothing"; fix?: Fix }
  | { kind: "plain" };

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const word = (name: string) => new RegExp(`(?<![\\p{L}\\p{N}_.])${escape(name)}(?![\\p{L}\\p{N}_])`, "u");

const TEXT_METHODS = "strip|lstrip|rstrip|lower|upper|casefold|title|capitalize|split|rsplit|splitlines|replace|startswith|endswith|find|count|isdigit|zfill|encode";
const EMPTY = [
  new RegExp(`AttributeError: 'NoneType' object has no attribute '(${TEXT_METHODS})'`),
  /TypeError: object of type 'NoneType' has no len\(\)/,
  /TypeError: can only concatenate str \(not "NoneType"\) to str/,
];

/**
 * Python's own words: the last line of the traceback which names the kind of the
 * error. The server's sentence around it may be translated.
 */
function bare(failed: Failed) {
  const printed = failed.type && failed.output?.split("\n").reverse().find((l) => l.startsWith(`${failed.type}: `));
  return printed || /(\w+(?:Error|Exception|Exit): [\s\S]*?)(\. Inputs: .*)?$/.exec(failed.error)?.[1] || failed.error;
}

function lineAt(source: string, line: number) {
  const lines = source.split("\n");
  const start = lines.slice(0, line - 1).reduce((sum, l) => sum + l.length + 1, 0);
  return { lines, start, text: lines[line - 1] ?? "" };
}

/** Puts `text` in place of what stands at `at` on the line. */
function onLine(source: string, line: number, at: number, length: number, text: string): Fix {
  const { start, text: now } = lineAt(source, line);
  return { start: start + at, end: start + at + length, text, shown: (now.slice(0, at) + text + now.slice(at + length)).trim() };
}

function column(failed: Failed, source: string, tables: Given[]): Explained | null {
  // The server names it only where the failed call looked a column up.
  const name = failed.missing_column;
  if (!name) return null;
  const has = [...new Set(tables.flatMap((t) => t.columns))];
  if (has.includes(name)) return null;
  const found = near(name, has);
  let fix: Fix | undefined;
  if (found && failed.line) {
    const places = [...lineAt(source, failed.line).text.matchAll(new RegExp(`(["'])${escape(name)}\\1`, "g"))];
    if (places.length === 1) fix = onLine(source, failed.line, places[0].index, places[0][0].length, JSON.stringify(found));
  }
  return { kind: "column", column: name, near: found, has, fix };
}

/** The column a variable of this line walks over: `for v in table["c"]`, or the row of `for row in table.to_pylist()`. */
function cameFrom(source: string, line: number, tables: Given[]) {
  const { lines, text } = lineAt(source, line);
  const found: { table: string; column: string; expression: string }[] = [];
  const indent = (l: string) => l.length - l.trimStart().length;
  // This line and the loops around it, the nearest first.
  const around = [text];
  for (let i = line - 2, depth = indent(text); i >= 0 && depth > 0; i--) {
    if (!lines[i].trim() || indent(lines[i]) >= depth) continue;
    depth = indent(lines[i]);
    around.push(lines[i]);
  }
  const names = tables.map((t) => escape(t.name)).join("|");
  if (!names) return found;
  for (const outer of around) {
    for (const m of outer.matchAll(new RegExp(`for\\s+([\\p{L}_][\\p{L}\\p{N}_]*)\\s+in\\s+(${names})(?:\\[\\s*(["'])(.+?)\\3\\s*\\]|\\.column\\(\\s*(["'])(.+?)\\5\\s*\\))`, "gu")))
      if (word(m[1]).test(text)) found.push({ table: m[2], column: m[4] ?? m[6], expression: m[1] });
    for (const m of outer.matchAll(new RegExp(`for\\s+([\\p{L}_][\\p{L}\\p{N}_]*)\\s+in\\s+(${names})\\.to_pylist\\(\\)`, "gu")))
      for (const use of text.matchAll(new RegExp(`(?<![\\p{L}\\p{N}_])${escape(m[1])}\\[\\s*(["'])(.+?)\\1\\s*\\]`, "gu")))
        found.push({ table: m[2], column: use[2], expression: use[0] });
  }
  return found;
}

/** `(value or "")` in the one place of the line where text is made of it. */
function orEmpty(source: string, line: number, expression: string): Fix | undefined {
  const { text } = lineAt(source, line), e = escape(expression), edge = "(?<![\\p{L}\\p{N}_.])";
  const uses = [
    new RegExp(`${edge}${e}(?=\\.(?:${TEXT_METHODS})\\()`, "gu"),
    new RegExp(`(?<=(?<![\\p{L}\\p{N}_.])len\\()${e}(?=\\))`, "gu"),
    new RegExp(`(?<=["']\\s*\\+\\s*)${e}(?![\\p{L}\\p{N}_.[(])`, "gu"),
    new RegExp(`${edge}${e}(?=\\s*\\+\\s*[fr]?["'])`, "gu"),
  ].flatMap((p) => [...text.matchAll(p)].map((m) => m.index));
  const places = [...new Set(uses)];
  return places.length === 1 ? onLine(source, line, places[0], expression.length, `(${expression} or "")`) : undefined;
}

function empty(failed: Failed, source: string, tables: Given[]): Explained | null {
  if (!EMPTY.some((p) => p.test(bare(failed)))) return null;
  if (!failed.line) return { kind: "empty" };
  const { text } = lineAt(source, failed.line);
  const from = cameFrom(source, failed.line, tables);
  // The values of the error name the empty one, where only one of them is on this line.
  const none = Object.entries(failed.locals ?? {}).filter(([name, value]) => String(value) === "None" && word(name).test(text)).map(([name]) => name);
  let expression = none.length === 1 ? none[0] : undefined;
  let origin = from.filter((f) => f.expression === expression);
  if (!expression && !none.length && from.length === 1) {
    expression = from[0].expression;
    origin = from;
  }
  const one = origin.length === 1 ? origin[0] : undefined;
  const known = one && tables.find((t) => t.name === one.table)?.columns.includes(one.column) ? one : undefined;
  return {
    kind: "empty",
    variable: expression,
    table: known?.table,
    column: known?.column,
    fix: expression ? orEmpty(source, failed.line, expression) : undefined,
  };
}

/** `return <first input>` at the end of run, where run returns no value anywhere. */
function nothing(failed: Failed, source: string): Explained | null {
  if (!(failed.returned ?? failed.error).includes("NoneType") || failed.type) return null;
  const lines = source.split("\n");
  const at = lines.findIndex((l) => /^def\s+run\s*\(/.test(l));
  if (at < 0) return { kind: "nothing" };
  const head = /^def\s+run\s*\(\s*([\p{L}_][\p{L}\p{N}_]*)/u.exec(lines[at])?.[1];
  let end = at + 1;
  while (end < lines.length && (!lines[end].trim() || /^\s|^[)\]}]/.test(lines[end]))) end++;
  while (end > at + 1 && !lines[end - 1].trim()) end--;
  const body = lines.slice(at + 1, end);
  if (!head || body.some((l) => /^\s*return[\s(]+[^\s#)]/.test(l))) return { kind: "nothing" };
  const margin = body.find((l) => /^\s+\S/.test(l))?.match(/^\s+/)![0] ?? "    ";
  const start = lines.slice(0, end).join("\n").length;
  return { kind: "nothing", fix: { start, end: start, text: `\n${margin}return ${head}`, shown: `return ${head}` } };
}

export function explain(failed: Failed, source: string, tables: Given[]): Explained {
  if (failed.missing) return { kind: "package", name: failed.missing };
  return column(failed, source, tables) ?? empty(failed, source, tables) ?? nothing(failed, source) ?? { kind: "plain" };
}
