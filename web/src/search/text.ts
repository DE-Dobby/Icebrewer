// The text of a found piece and of an answer, taken apart. Nothing here is read
// as HTML: the page builds elements which only ever get text.

// The scripts which search takes apart into pairs: retrieval.JOINED.
const JOINED = [[0x0e00, 0x0eff], [0x1000, 0x109f], [0x1100, 0x11ff], [0x1780, 0x17ff], [0x19e0, 0x19ff],
  [0x2e80, 0x2fdf], [0x3005, 0x3007], [0x3021, 0x3029], [0x3040, 0x30ff], [0x3130, 0x318f], [0x31f0, 0x31ff],
  [0x3400, 0x4dbf], [0x4e00, 0x9fff], [0xa960, 0xa97f], [0xa9e0, 0xa9ff], [0xaa60, 0xaa7f], [0xac00, 0xd7ff],
  [0xf900, 0xfaff], [0x1aff0, 0x1b16f], [0x20000, 0x3ffff]];
// A letter, mark or digit of another script next to a word makes it go on.
const goesOn = `(?![${JOINED.map(([a, b]) => `\\u{${a.toString(16)}}-\\u{${b.toString(16)}}`).join("")}])[\\p{L}\\p{M}\\p{N}_]`;
const wordBefore = new RegExp(goesOn + "$", "u"), wordAfter = new RegExp("^" + goesOn, "u");

/** A piece's text in parts, the found words marked. words: [characters, whole word]. */
export function marked(text: string, words: [string, boolean][]): { text: string; mark: boolean }[] {
  // Search reads the text normalized and without case, which changes its
  // length. from and to say which part of the text each character came from.
  let low = "";
  const from: number[] = [], to: number[] = [];
  for (const { segment, index } of new Intl.Segmenter().segment(text)) {
    const same = segment.normalize("NFKC").toLowerCase();
    for (let i = 0; i < same.length; i++) {
      from.push(index);
      to.push(index + segment.length);
    }
    low += same;
  }
  const found: [number, number][] = [];
  for (const [word, whole] of words)
    for (let at = low.indexOf(word); at >= 0; at = low.indexOf(word, at + 1)) {
      const end = at + word.length;
      // Two units, so that a character outside the BMP is seen whole.
      if (!whole || (!wordBefore.test(low.slice(Math.max(0, at - 2), at)) && !wordAfter.test(low.slice(end, end + 2))))
        found.push([from[at], to[end - 1]]);
    }
  const parts: { text: string; mark: boolean }[] = [];
  const put = (piece: string, mark: boolean) => {
    if (!piece) return;
    const last = parts.at(-1);
    if (last && last.mark === mark) last.text += piece;
    else parts.push({ text: piece, mark });
  };
  let done = 0;
  for (let [a, b] of found.sort((x, y) => x[0] - y[0])) {
    if (b <= done) continue;
    a = Math.max(a, done);
    put(text.slice(done, a), false);
    put(text.slice(a, b), true);
    done = b;
  }
  put(text.slice(done), false);
  return parts;
}

export type Inline = string | { code: string } | { strong: Inline[] } | { source: string };
export type Block =
  | { kind: "p"; parts: Inline[] }
  | { kind: "pre"; code: string }
  | { kind: "ul" | "ol"; items: { value?: number; parts: Inline[] }[] };

// Bold, code, lists and source numbers. A link is its words alone.
export function inline(text: string): Inline[] {
  const out: Inline[] = [];
  text.split(/(`[^`\n]+`)/).forEach((part, i) => {
    if (i % 2) return void out.push({ code: part.slice(1, -1) });
    part = part.replace(/\[([^\]\n]*)\]\([^()\s]*\)/g, "$1");
    // Not the ** of a path pattern such as data/**/*.csv.
    part.split(/(?<![*/])\*\*(?=[^\s*/])(.+?)(?<=[^\s*/])\*\*(?![*/])/).forEach((run, bold) => {
      const into: Inline[] = [];
      run.split(/(\[\d+(?:, \d+)*\])/).forEach((piece, cited) => {
        if (!(cited % 2)) {
          if (piece) into.push(piece);
          return;
        }
        for (const source of piece.match(/\d+/g)!) into.push({ source });
      });
      if (bold % 2) out.push({ strong: into });
      else out.push(...into);
    });
  });
  return out;
}

export function blocks(answer: string): Block[] {
  const out: Block[] = [];
  type List = Extract<Block, { kind: "ul" | "ol" }>;
  let list = null as List | null, paragraph: Extract<Block, { kind: "p" }> | null = null;
  let code: Extract<Block, { kind: "pre" }> | null = null;
  for (const line of answer.split("\n")) {
    if (/^\s*```/.test(line)) {
      if (code) code = null;
      else out.push((code = { kind: "pre", code: "" }));
      list = paragraph = null;
      continue;
    }
    if (code) {
      code.code += line + "\n";
      continue;
    }
    const item = line.match(/^\s*(?:([-*•])|(\d{1,9})[.)])\s+(.*)$/);
    if (item) {
      const kind = item[1] ? "ul" : "ol";
      if (list?.kind !== kind) out.push((list = { kind, items: [] }));
      list!.items.push({ ...(item[2] ? { value: Number(item[2]) } : {}), parts: inline(item[3]) });
      paragraph = null;
    } else if (!line.trim()) paragraph = null;
    else {
      const parts = inline(line.replace(/^#{1,6} +/, ""));
      if (paragraph) paragraph.parts.push("\n", ...parts);
      else out.push((paragraph = { kind: "p", parts }));
      list = null;
    }
  }
  return out;
}
