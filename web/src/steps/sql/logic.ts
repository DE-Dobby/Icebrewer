// What the SQL step decides without the page: completion, the unknown name and
// where it is written.
const words = new Set(("all and any array as asc between both by case cast check column constraint create cross current current_date current_time current_timestamp default desc distinct do else end except exists false fetch filter first following for foreign from full group grouping having in inner intersect interval into is join last lateral leading left like limit natural no not null nulls offset on only or order outer over partition position primary qualify range references right row rows select session_user set some symmetric table tablesample then to trailing true union unique user using values when where window with").split(" "));

export const functions: [string, string?][] = [["count", "count(*)"], ["sum"], ["avg"], ["min"], ["max"], ["round"], ["coalesce"], ["nullif"], ["abs"], ["floor"], ["ceil"], ["lower"], ["upper"], ["trim"], ["length"], ["substr"], ["replace"], ["concat"], ["starts_with"], ["ends_with"], ["contains"], ["strpos"], ["split_part"], ["regexp_replace"], ["date_trunc"], ["date_part"], ["to_date"], ["to_timestamp"], ["row_number", "row_number() OVER ()"], ["median"], ["approx_distinct"], ["string_agg"], ["array_agg"]];

/** How a name is written: the old page says which names may stand bare. */
export type Names = { bare: (name: string) => boolean; quoted: (name: string) => string };
export const ident = (names: Names, name: string) => (names.bare(name) && !words.has(name) ? name : names.quoted(name));

export type Context = { start: number; end: number; prefix: string; quoted: boolean; owner: string | null };

/** What is being typed at the caret, or null inside text and comments. */
export function contextAt(value: string, caret: number): Context | null {
  let mode = "", quoteAt = 0;
  for (let i = 0; i < caret; i++) {
    const c = value[i], next = value[i + 1];
    if (mode === "'") { if (c === "'") { if (next === "'") i++; else mode = ""; } }
    else if (mode === '"') { if (c === '"') { if (next === '"') i++; else mode = ""; } }
    else if (mode === "--") { if (c === "\n") mode = ""; }
    else if (mode === "/*") { if (c === "*" && next === "/") { mode = ""; i++; } }
    else if (c === "'") mode = "'";
    else if (c === '"') { mode = '"'; quoteAt = i; }
    else if (c === "-" && next === "-") mode = "--";
    else if (c === "/" && next === "*") { mode = "/*"; i++; }
  }
  if (mode && mode !== '"') return null;
  const before = value.slice(0, caret);
  let start: number, prefix: string, end = caret;
  if (mode === '"') {
    start = quoteAt;
    prefix = value.slice(quoteAt + 1, caret).replaceAll('""', '"');
    if (value[caret] === '"') end++;
  } else {
    prefix = before.match(/[\p{L}\p{N}_]*$/u)![0];
    start = caret - prefix.length;
  }
  const owner = value.slice(0, start).match(/(?:"((?:[^"]|"")*)"|([\p{L}_][\p{L}\p{N}_]*))\.$/u);
  return { start, end, prefix, quoted: mode === '"', owner: owner ? (owner[1]?.replaceAll('""', '"') ?? owner[2].toLowerCase()) : null };
}

export type Column = { name: string; type: string; example?: unknown };
export type Source = { step: string; title: string; columns?: Column[] };
export type Item = { label: string; note: string; insert: string; back?: number; group: number };
export type Words = Names & { typeName: (type: string) => string; inputNote: string; functionNote: string };

export function matches(context: Context, sources: Source[], say: Words): Item[] {
  const wanted = context.prefix.toLowerCase();
  const owned = sources.find((s) => s.step === context.owner);
  const items: Item[] = [], seen = new Set<string>();
  for (const source of owned ? [owned] : sources) {
    for (const column of source.columns || []) {
      if (seen.has(column.name)) continue;
      seen.add(column.name);
      items.push({ label: column.name, note: say.typeName(column.type), insert: context.quoted ? say.quoted(column.name) : ident(say, column.name), group: 0 });
    }
  }
  if (!owned && context.owner === null && !context.quoted) {
    for (const source of sources) items.push({ label: source.step, note: say.inputNote, insert: ident(say, source.step), group: 1 });
    for (const [name, whole] of functions)
      items.push({ label: name, note: say.functionNote, insert: whole ?? name + "()", back: whole ? 0 : 1, group: 2 });
  }
  if (!wanted) return items.filter((item) => item.group === 0);
  const rank = (item: Item) => (item.label.toLowerCase().startsWith(wanted) ? 0 : item.group === 0 && item.label.toLowerCase().includes(wanted) ? 1 : 2);
  return items.filter((item) => rank(item) < 2).sort((a, b) => rank(a) - rank(b) || a.group - b.group);
}

/** Whether a table is named next: after FROM and JOIN, and after a comma in their list. */
export function namesTable(before: string) {
  const found = /\b(from|join)\s+(?:(?:"(?:[^"]|"")*"|[\p{L}\p{N}_]+)(?:\s+(?:as\s+)?[\p{L}\p{N}_]+)?\s*,\s*)*$/iu.exec(before);
  if (!found) return false;
  const head = before.slice(0, found.index);
  // These say FROM before a value: IS DISTINCT FROM, and inside a few functions.
  if (/\bdistinct\s+$/i.test(head)) return false;
  let open = 0;
  for (let i = head.length - 1; i >= 0; i--) {
    if (head[i] === ")") open++;
    else if (head[i] === "(" && !open--) return !/\b(extract|trim|substring|overlay)\s*$/i.test(head.slice(0, i));
  }
  return true;
}

/** The list to show at the caret, or null when there is nothing to offer. */
export function suggest(value: string, caret: number, forced: boolean, sources: () => Source[], say: Words) {
  const context = contextAt(value, caret);
  if (!context || (!forced && !context.prefix && context.owner === null && !context.quoted)) return null;
  const word = context.prefix.toLowerCase();
  if (!forced && !context.quoted && context.owner === null && (words.has(word) || /^\d/.test(word))) return null;
  const before = value.slice(0, context.start);
  // A new name is being made up.
  if (!forced && /\bas\s+$/i.test(before)) return null;
  const inputs = sources();
  const items = context.owner === null && namesTable(before)
    ? inputs.filter((s) => s.step.toLowerCase().startsWith(word)).map((s) => ({ label: s.step, note: say.inputNote, insert: context.quoted ? say.quoted(s.step) : ident(say, s.step), group: 1 }))
    : matches(context, inputs, say).slice(0, 50);
  // Nothing to offer for a word that is already written out: a name the query knows stays.
  if (!items.length || (!forced && !context.quoted && items.some((i) => i.group < 2 && i.label === context.prefix))) return null;
  return { items, context };
}

/** The name among these which was probably meant. */
export function near(name: string, names: string[]): string | null {
  const distance = (a: string, b: string) => {
    let row = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i++) {
      const next = [i];
      for (let j = 1; j <= b.length; j++) next[j] = Math.min(next[j - 1] + 1, row[j] + 1, row[j - 1] + Number(a[i - 1] !== b[j - 1]));
      row = next;
    }
    return row[b.length];
  };
  const wanted = name.toLowerCase();
  const found = names.map((n) => [n, distance(wanted, n.toLowerCase())] as const).sort((a, b) => a[1] - b[1])[0];
  return found && found[1] <= Math.max(1, Math.floor(wanted.length / 3)) ? found[0] : null;
}

/** Where the unknown name is written, on the reported line first. */
export function find(text: string, name: string, line?: number) {
  const lines = text.split("\n");
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const pattern = new RegExp(`"${escaped.replaceAll('"', '""')}"|(?<![\\p{L}\\p{N}_"'])${escaped}(?![\\p{L}\\p{N}_"'])`, "iu");
  const order = line! > 0 && line! <= lines.length ? [line! - 1, ...lines.keys()] : [...lines.keys()];
  for (const i of order) {
    const match = lines[i].match(pattern);
    if (match) {
      const offset = lines.slice(0, i).reduce((sum, l) => sum + l.length + 1, 0) + match.index!;
      return { start: offset, end: offset + match[0].length, line: i + 1 };
    }
  }
}

/** The span of a line, counted from 1, or undefined when there is none. */
export function lineSpan(text: string, line: number) {
  const lines = text.split("\n");
  if (!(line > 0 && line <= lines.length)) return;
  const start = lines.slice(0, line - 1).reduce((sum, l) => sum + l.length + 1, 0);
  return { start, end: start + lines[line - 1].length };
}
