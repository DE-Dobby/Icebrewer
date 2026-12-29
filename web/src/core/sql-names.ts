// The table names a SQL step writes. A step reads its inputs by name, so a name
// follows when a step is put in between or taken out, where that is certain.

interface Token {
  /** A word in small letters or a quoted name as written; else the mark. */
  text: string;
  name: boolean;
  quoted: boolean;
  start: number;
  end: number;
}

// As DataFusion reads them. Comments and texts hold no names; a name in double
// quotes or backticks keeps its letters. A comment may hold another comment.
const SPACE = /\s+|--[^\n]*/y;
// '..', E'..' with its backslashes, and $$..$$ or $tag$..$tag$.
const TEXT = /[Ee]'(?:\\[\s\S]|''|[^'\\])*'|'(?:[^']|'')*'|(\$(?:[\p{L}_][\p{L}\p{N}_]*)?\$)[\s\S]*?\1/uy;
const QUOTED = /"(?:[^"]|"")*"|`(?:[^`]|``)*`/y;
const WORD = /[\p{L}_][\p{L}\p{N}_$]*/uy;
const OPENED = /^(?:'|"|`|\$(?:[\p{L}_][\p{L}\p{N}_]*)?\$)/u;

/** Where the comment which starts at ``at`` ends, or -1 where it does not. */
function commentEnd(sql: string, at: number) {
  const marks = /\/\*|\*\//g;
  marks.lastIndex = at;
  for (let depth = 0, m; (m = marks.exec(sql)); ) {
    depth += m[0] === "/*" ? 1 : -1;
    if (!depth) return marks.lastIndex;
  }
  return -1;
}

/** The words, names and marks. ``open`` where a text or comment has no end, so
 * that what follows cannot be told. */
function read(sql: string): Token[] & { open?: boolean } {
  const tokens: Token[] & { open?: boolean } = [];
  let at = 0;
  const next = (pattern: RegExp) => {
    pattern.lastIndex = at;
    return pattern.exec(sql)?.[0];
  };
  const add = (length: number, text: string, name = false, quoted = false) => {
    tokens.push({ text, name, quoted, start: at, end: at + length });
    at += length;
  };
  while (at < sql.length) {
    let found: string | undefined;
    if (sql.startsWith("/*", at)) {
      const end = commentEnd(sql, at);
      tokens.open ||= end < 0;
      at = end < 0 ? sql.length : end;
    } else if ((found = next(SPACE))) at += found.length;
    else if ((found = next(TEXT))) add(found.length, "'");
    else if ((found = next(QUOTED))) add(found.length, found.slice(1, -1).split(found[0] + found[0]).join(found[0]), true, true);
    else if ((found = next(WORD))) add(found.length, found.toLowerCase(), true);
    else {
      tokens.open ||= OPENED.test(sql.slice(at));
      add(1, sql[at]);
    }
  }
  return tokens;
}

/** The tokens without the schema before a table: public.x and
 * datafusion.public.x read the table registered as x. It is left out only where
 * a table is named, or a column follows the table, so that a column of a table
 * which is itself called public stays one. */
function unqualified(tokens: Token[] & { open?: boolean }) {
  const is = (i: number, word: string) => !!tokens[i]?.name && tokens[i].text === word;
  const dot = (i: number) => tokens[i]?.text === "." && !tokens[i].name;
  const out: Token[] & { open?: boolean } = [];
  out.open = tokens.open;
  for (let i = 0; i < tokens.length; i++) {
    const length = is(i, "datafusion") && dot(i + 1) && is(i + 2, "public") && dot(i + 3) ? 4 : is(i, "public") && dot(i + 1) ? 2 : 0;
    const before = tokens[i - 1]?.text;
    if (length && !dot(i - 1) && tokens[i + length]?.name && (before === "from" || before === "join" || before === "," || dot(i + length + 1))) i += length;
    out.push(tokens[i]);
  }
  return out;
}

/** Whether the token names a table: it stands after FROM or JOIN. In
 * EXTRACT(.. FROM x) and its like, and in IS DISTINCT FROM x, x is a value. */
function tables(tokens: Token[]) {
  const open: string[] = [], at = new Set<number>();
  tokens.forEach((token, i) => {
    if (token.text === "(" && !token.name) open.push(tokens[i - 1]?.text || "");
    else if (token.text === ")" && !token.name) open.pop();
    const before = tokens[i - 1];
    if (!token.name || !before || before.quoted || (before.text !== "from" && before.text !== "join")) return;
    if (before.text === "from" && (/^(extract|trim|substring|overlay)$/.test(open.at(-1) || "") || tokens[i - 2]?.text === "distinct")) return;
    const after = tokens[i + 1]?.text;
    if (after !== "." && after !== "(") at.add(i);
  });
  return at;
}

/** The token after the parenthesis which closes the one at ``i``. */
function after(tokens: Token[], i: number) {
  for (let depth = 0; i < tokens.length; i++) {
    if (tokens[i].text === "(" && !tokens[i].name) depth++;
    else if (tokens[i].text === ")" && !tokens[i].name && !--depth) return i + 1;
  }
  return i;
}

/** The tables the SQL reads, without those it makes itself with WITH. */
export function tableNames(sql: string): string[] {
  const tokens = unqualified(read(sql)), made = new Set<string>(), found = tables(tokens);
  tokens.forEach((t, i) => {
    if (!t.name) return;
    // ``w AS (`` and ``w (columns) AS (``.
    const as = tokens[i + 1]?.text === "(" ? after(tokens, i + 1) : i + 1;
    if (tokens[as]?.text === "as" && tokens[as + 1]?.text === "(") made.add(t.text);
  });
  // ``FROM a, b`` and ``FROM a x, b``: the others are read as well.
  for (const i of found) {
    let j = i + 1;
    if (tokens[j]?.text === "as") j++;
    if (tokens[j]?.name && (tokens[j].quoted || !RESERVED.test(tokens[j].text))) j++;
    if (tokens[j]?.text === "," && tokens[j + 1]?.name && tokens[j + 2]?.text !== "(") found.add(j + 1);
  }
  return [...new Set([...found].map((i) => tokens[i].text).filter((name) => !made.has(name)))];
}

/** Words which cannot name a table without quotes. */
const RESERVED = /^(all|and|as|by|case|cross|distinct|else|end|except|filter|from|full|group|having|in|inner|intersect|join|left|limit|natural|not|null|offset|on|or|order|outer|right|select|table|then|union|using|values|when|where|window|with)$/;

/** The SQL reading ``next`` where it read ``old``, or null where that is not
 * certain: the word ``old`` also names something else, or ``next`` is taken. */
export function renameTable(sql: string, old: string, next: string): string | null {
  const tokens = unqualified(read(sql)), at = tables(tokens);
  if (tokens.open) return null;
  const uses = tokens.flatMap((t, i) => (t.name && t.text === old ? [i] : []));
  // Each use is the table itself or says whose column follows.
  const sure = uses.every((i) => at.has(i) || (tokens[i + 1]?.text === "." && tokens[i - 1]?.text !== "."));
  if (!sure || !uses.some((i) => at.has(i)) || tokens.some((t) => t.name && t.text === next)) return null;
  for (const i of uses.reverse()) {
    const { start, end, quoted } = tokens[i];
    // Without quotes a name is read in small letters and holds no hyphen.
    const mark = quoted ? sql[start] : !/^[a-z_][a-z0-9_]*$/.test(next) || RESERVED.test(next) ? '"' : "";
    sql = sql.slice(0, start) + mark + (mark ? next.split(mark).join(mark + mark) : next) + mark + sql.slice(end);
  }
  return sql;
}
