// What the Python step decides without the page: settings typed into fields,
// what a press puts into the code and how lines are indented.

export type Setting = { name: string; kind: "number" | "text" | "choice" | "date" | "column"; whole?: boolean; default: unknown; choices?: unknown[] };

/** A value of the job file as a field shows it. */
export const shown = (value: unknown): string =>
  value === null || value === undefined ? "" : typeof value === "object" ? String((value as { number?: string }).number ?? "") : String(value);

/** A number typed into a field, or undefined while it is not one. */
export function numberFrom(text: string, whole: boolean) {
  const value = text.trim();
  if (!(whole ? /^-?\d+$/ : /^-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/).test(value)) return undefined;
  const number = Number(value);
  // What a page's number cannot hold goes as its own text.
  return !Number.isFinite(number) || (whole && !Number.isSafeInteger(number)) ? { number: value } : number;
}

/** Whether the caret, at the end of `before`, stands inside a string. */
export function inString(before: string) {
  const line = before.slice(before.lastIndexOf("\n") + 1);
  let quote = "";
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quote) {
      if (c === "\\") i++;
      else if (c === quote) quote = "";
    } else if (c === '"' || c === "'") quote = c;
    else if (c === "#") return false;
  }
  return !!quote;
}

/** A column's name as a press puts it into the code. */
export const columnCode = (before: string, name: string) => (inString(before) ? name : JSON.stringify(name));

/** Whether the list of what may follow is asked for after this text. */
export function wantsList(before: string) {
  if (/(^|[^\w.])\d+\.?$/.test(before)) return false;
  return inString(before) ? /[\p{L}\p{N}_"'[]$/u.test(before) : /(?:[\p{L}_][\p{L}\p{N}_]*|\.)$/u.test(before) && !/#/.test(before.slice(before.lastIndexOf("\n") + 1));
}

/** What a chosen item replaces, what goes there and how far back the caret goes. */
export function accept(text: string, caret: number, prefix: number, item: { name: string; kind: string }) {
  const start = caret - prefix, line = text.slice(text.lastIndexOf("\n", start - 1) + 1, start);
  const call = item.kind === "function" && text[caret] !== "(" && !/^\s*(from|import)\b|^\s*@/.test(line) && !inString(text.slice(0, start));
  return { start, end: caret, insert: item.name + (call ? "()" : ""), back: call ? 1 : 0 };
}

/** The indent of a new line after this text. */
export function indent(before: string) {
  const line = before.slice(before.lastIndexOf("\n") + 1);
  const own = line.match(/^ */)![0];
  return /:\s*(#.*)?$/.test(line) ? own + "    " : own;
}

/** Tab or Shift+Tab over a selection: the lines it touches, moved by four spaces. */
export function shift(text: string, start: number, end: number, out: boolean) {
  const from = text.lastIndexOf("\n", start - 1) + 1;
  const last = end > start && text[end - 1] === "\n" ? end - 1 : end;
  const to = text.indexOf("\n", last) < 0 ? text.length : text.indexOf("\n", last);
  const lines = text.slice(from, to).split("\n");
  const next = lines.map((line) => (out ? line.replace(/^ {1,4}/, "") : line && "    " + line));
  const first = next[0].length - lines[0].length, all = next.join("\n").length - (to - from);
  return { from, to, insert: next.join("\n"), start: Math.max(from, start + first), end: Math.max(from, end + all) };
}

/** The file of a step which has none yet: a function which returns its input. */
export function template(inputs: string[]) {
  const names = inputs.map((name, i) => (/^[A-Za-z_]\w*$/.test(name) && !/^(False|None|True|and|as|def|for|from|if|in|is|not|or|run|run_date)$/.test(name) ? name : "table" + (i + 1)));
  if (!names.length) names.push("table");
  return `def run(${names.join(", ")}):\n    return ${names[0]}\n`;
}

const PYTHON_WORDS = new Set(
  "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield run_date".split(" "),
);

/** A step's key as the name of a parameter which is not taken yet. */
export function parameterName(key: string, taken: string[]) {
  let name = key.replace(/[^\p{L}\p{N}_]/gu, "_");
  if (!/^[\p{L}_]/u.test(name) || PYTHON_WORDS.has(name)) name = "t_" + name;
  let next = name;
  for (let i = 2; taken.includes(next); i++) next = name + "_" + i;
  return next;
}

/**
 * `run` with one more table, after the last one it takes, annotated as that one
 * is: what a table arrives as goes by its annotation. Undefined where the line
 * cannot be read with certainty.
 */
export function withParameter(source: string, inputs: string[], name: string) {
  const head = /^def\s+run\s*\(/m.exec(source);
  if (!head) return;
  const open = head.index + head[0].length;
  const last = inputs.at(-1);
  let at = open, added = name + (source.slice(open).trimStart().startsWith(")") ? "" : ", ");
  if (last) {
    const found = new RegExp(`(?<![\\p{L}\\p{N}_])${last}(?![\\p{L}\\p{N}_])(\\s*:\\s*[\\p{L}\\p{N}_.]+)?(?=\\s*[,)])`, "u").exec(source.slice(open));
    if (!found) return;
    at = open + found.index + found[0].length;
    added = ", " + name + (found[1] ?? "");
  }
  const end = source.indexOf("\n", at);
  const line = source.slice(source.lastIndexOf("\n", at) + 1, end < 0 ? source.length : end);
  const column = at - (source.lastIndexOf("\n", at) + 1);
  return { start: at, end: at, text: added, shown: (line.slice(0, column) + added + line.slice(column)).trim() };
}
