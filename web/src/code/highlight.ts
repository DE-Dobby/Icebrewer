// Colours for SQL and Python. Only what a reader needs to find their place:
// words of the language, text, numbers, comments and called names. No page.
export type Language = "sql" | "python";
export type Part = [kind: "" | "key" | "text" | "number" | "comment" | "call", text: string];

const words: Record<Language, Set<string>> = {
  sql: new Set(("all and anti any as asc between by case cast create cross current delete desc distinct else end except exists false filter first following from full group having ilike in inner insert intersect interval into is join last lateral left like limit natural not null nulls offset on or order outer over partition preceding qualify range right rows select semi set then true unbounded union unnest update using values when where window with").split(" ")),
  python: new Set(("False None True and as assert async await break case class continue def del elif else except finally for from global if import in is lambda match nonlocal not or pass raise return try while with yield").split(" ")),
};

// What ends each thing which may go on over lines.
const closers: Record<string, RegExp> = {
  "/*": /\*\//, "'": /'(?!')/, '"': /"(?!")/, "'''": /'''/, '"""': /"""/,
};

const patterns: Record<Language, RegExp> = {
  sql: /(--.*)|(\/\*|')|("(?:[^"]|"")*"?)|(\d+(?:\.\d+)?)|([\p{L}_][\p{L}\p{N}_$]*)/gu,
  python: /(#.*)|([rRbBuUfF]{0,2}(?:'''|"""))|([rRbBuUfF]{0,2}(?:'(?:\\.|[^'\\])*'?|"(?:\\.|[^"\\])*"?))|(\d[\d_]*(?:\.\d+)?)|([\p{L}_][\p{L}\p{N}_]*)/gu,
};

/** One line, given what was open at its start. Answers what is open at its end. */
export function paintLine(line: string, language: Language, open: string): { parts: Part[]; open: string } {
  const parts: Part[] = [];
  let at = 0;
  const add = (kind: Part[0], end: number) => {
    if (end > at) parts.push([kind, line.slice(at, end)]);
    at = end;
  };
  // Goes on inside what is open, from `from`.
  const inside = (from: number) => {
    let end = -1;
    if (open === "'") {
      // Two quotes are one quote inside SQL text.
      for (let i = from; i < line.length; i++) {
        if (line[i] !== "'") continue;
        if (line[i + 1] === "'") i++;
        else { end = i + 1; break; }
      }
    } else {
      const found = closers[open].exec(line.slice(from));
      if (found) end = from + found.index + found[0].length;
    }
    const kind = open === "/*" ? "comment" : "text";
    if (end < 0) add(kind, line.length);
    else { add(kind, end); open = ""; }
  };
  if (open) inside(0);
  const pattern = new RegExp(patterns[language]);
  while (!open) {
    pattern.lastIndex = at;
    const found = pattern.exec(line);
    if (!found) break;
    add("", found.index);
    const end = found.index + found[0].length;
    const [, comment, long, quote, number, word] = found;
    if (comment) add("comment", end);
    else if (long) {
      open = language === "sql" ? long : long.slice(-3);
      inside(end);
    } else if (quote !== undefined) add(language === "sql" ? "" : "text", end);
    else if (number) add("number", end);
    else {
      const key = words[language].has(language === "sql" ? word.toLowerCase() : word);
      add(key ? "key" : line[end] === "(" ? "call" : "", end);
    }
  }
  add("", line.length);
  return { parts, open };
}

/** What is open at the start of every line. */
export function opens(lines: string[], language: Language) {
  const found: string[] = [];
  let open = "";
  for (const line of lines) {
    found.push(open);
    // Only a line which may open or close something is read in full.
    if (open || /['"]|\/\*/.test(line)) open = paintLine(line, language, open).open;
  }
  return found;
}
