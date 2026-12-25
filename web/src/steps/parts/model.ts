// Which part of each document a file step reads: {path: choice}. A file without
// a choice is read whole.
export type Box = [number, number, number, number];
export type PdfChoice = { box?: Box; pages?: Record<string, Box[]> };
export type TextPart = { heading?: string; text?: string; before?: string; after?: string };
export type Choice = PdfChoice & {
  blocks?: string[];
  slides?: Record<string, { without: string[] }>;
  notes?: boolean;
  parts?: TextPart[];
};
export type Parts = Record<string, Choice>;

export type Block = { id: string; type: string; level: number; text: string; rows: string[][] };
export type SlideBox = { id: string; text: string; x: number; y: number; w: number; h: number };
export type Slide = { id: string; number: number; boxes: SlideBox[]; notes?: string };
export type Heading = { path: string; start: number; end: number };
export type Outline =
  | { kind: "pdf"; size: [number, number]; pages: number }
  | { kind: "docx"; blocks: Block[] }
  | { kind: "pptx"; size: [number, number]; slides: Slide[] }
  | { kind: "text"; text: string; headings: Heading[] };

export const isDocument = (path: string) => /\.(md|markdown|txt|pdf|docx|pptx)$/i.test(path);
/** Whether a file step has the section at all. */
export const hasSection = (path: string, parts: unknown) => /(\.(md|markdown|txt|pdf|docx|pptx)|\*)$/i.test(path) || !!parts;
export const fileName = (path: string) => path.split(/[\\/]/).pop()!;

/** The documents of the pattern and the chosen files which have gone, the chosen ones first. */
export function listFiles(files: string[], chosen: Parts) {
  const all = [...files.filter(isDocument), ...Object.keys(chosen).filter((p) => !files.includes(p))];
  return all.sort((a, b) => Number(!!chosen[b]) - Number(!!chosen[a]));
}

/** The step's choices with one file's set or removed; undefined when none is left. */
export function withChoice(parts: Parts | undefined, path: string, choice: Choice | null): Parts | undefined {
  const next = { ...(parts || {}) };
  if (choice) next[path] = choice;
  else delete next[path];
  return Object.keys(next).length ? next : undefined;
}

// PDF boxes are shares of the page: [left, top, right, bottom].
const clamp = (v: number) => Math.min(1, Math.max(0, v));
const round = (v: number) => Math.round(v * 10000) / 10000;

/** A page follows the box of every page until it gets boxes of its own. */
export function pageBoxes(choice: Choice | null, page: number, perPage: boolean): Box[] {
  const common: Box[] = choice?.box ? [choice.box] : [];
  return perPage ? choice?.pages?.[page] ?? common : common;
}

const pdfChoice = (box: Box | undefined, pages: Record<string, Box[]>): Choice | null => {
  const next = { ...(box && { box }), ...(Object.keys(pages).length && { pages }) };
  return Object.keys(next).length ? next : null;
};

export function setBoxes(choice: Choice | null, page: number, perPage: boolean, list: Box[]): Choice | null {
  const box = choice?.box;
  const pages = { ...(choice?.pages || {}) };
  let every = box;
  if (!perPage) every = list.at(-1);
  // An empty list leaves the page out, where the other pages have a box.
  else if (list.length || box) pages[page] = list;
  else delete pages[page];
  return pdfChoice(every, pages);
}

export function followEvery(choice: Choice, page: number): Choice | null {
  const pages = { ...choice.pages };
  delete pages[page];
  return pdfChoice(choice.box, pages);
}

/** The arrows move a box, Shift and arrows resize it, Alt makes the step small. */
export function keyBox(x: Box, key: string, shift: boolean, alt: boolean): Box | null {
  const arrow = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[key];
  if (!arrow) return null;
  const step = alt ? 0.002 : 0.01;
  const [dx, dy] = [arrow[0] * step, arrow[1] * step];
  if (shift) return [x[0], x[1], round(Math.max(x[0] + 0.01, clamp(x[2] + dx))), round(Math.max(x[1] + 0.01, clamp(x[3] + dy)))];
  const mx = Math.min(1 - x[2], Math.max(-x[0], dx)), my = Math.min(1 - x[3], Math.max(-x[1], dy));
  return [x[0] + mx, x[1] + my, x[2] + mx, x[3] + my].map(round) as Box;
}

/** A pointer pulled from (x0,y0) to (x,y): a new box, a box moved, or a corner pulled. */
export function dragBox(start: Box | null, corner: string | undefined, x0: number, y0: number, x: number, y: number): Box | null {
  let box: Box;
  if (!start) box = [Math.min(x0, x), Math.min(y0, y), Math.max(x0, x), Math.max(y0, y)];
  else if (corner) {
    const [l, t, r, b] = start, fx = corner[1] === "w" ? r : l, fy = corner[0] === "n" ? b : t;
    const px = (corner[1] === "w" ? l : r) + x - x0, py = (corner[0] === "n" ? t : b) + y - y0;
    box = [Math.min(fx, clamp(px)), Math.min(fy, clamp(py)), Math.max(fx, clamp(px)), Math.max(fy, clamp(py))];
  } else {
    const [l, t, r, b] = start, dx = Math.min(1 - r, Math.max(-l, x - x0)), dy = Math.min(1 - b, Math.max(-t, y - y0));
    box = [l + dx, t + dy, r + dx, b + dy];
  }
  // A sliver is a slip of the hand.
  if (box[2] - box[0] < 0.01 || box[3] - box[1] < 0.01) return null;
  return box.map(round) as Box;
}

/** Which Word blocks are read: chosen, or taken with a chosen heading above. */
export function blockRows(blocks: Block[], chosen: Set<string>) {
  let under = 0;
  return blocks.map((block) => {
    if (under && block.type === "heading" && block.level <= under) under = 0;
    const taken = !!under, on = taken || chosen.has(block.id);
    if (!under && block.type === "heading" && chosen.has(block.id)) under = block.level;
    return { block, taken, on };
  });
}

export function toggleBlock(blocks: Block[], chosen: Set<string>, block: Block, checked: boolean): Set<string> {
  const ids = new Set(chosen);
  if (!checked) ids.delete(block.id);
  else {
    ids.add(block.id);
    // What stands under a heading comes with it.
    if (block.type === "heading")
      for (let i = blocks.indexOf(block) + 1; i < blocks.length; i++) {
        const next = blocks[i];
        if (next.type === "heading" && next.level <= block.level) break;
        ids.delete(next.id);
      }
  }
  return ids;
}
export const blockChoice = (ids: Set<string>): Choice | null => (ids.size ? { blocks: [...ids] } : null);

export const slideChoice = (slides: Record<string, { without: string[] }>, before: Choice | null): Choice | null =>
  Object.keys(slides).length ? { slides, notes: before?.notes ?? true } : null;

/** A press on a slide's text box. On a slide not yet chosen it chooses it with this box alone. */
export function pressBox(slide: Slide, chosen: { without: string[] } | undefined, id: string): { without: string[] } {
  const without = chosen?.without || [];
  const left = chosen ? without : slide.boxes.map((b) => b.id).filter((b) => b !== id);
  return { without: chosen ? (left.includes(id) ? left.filter((b) => b !== id) : [...left, id]) : left };
}

// The program counts characters, the page UTF-16 units.
export function units(text: string, count: number) {
  let i = 0;
  while (count-- > 0 && i < text.length) i += text.codePointAt(i)! > 0xffff ? 2 : 1;
  return i;
}

export function spanOf(text: string, headings: Heading[], part: TextPart): [number, number] | null {
  if (part.heading != null) {
    const found = headings.find((h) => h.path === part.heading);
    return found ? [units(text, found.start), units(text, found.end)] : null;
  }
  let at = text.indexOf(part.before! + part.text! + part.after!);
  if (at >= 0) at += part.before!.length;
  else at = text.indexOf(part.text!);
  return at < 0 ? null : [at, at + part.text!.length];
}

/** The text cut at the chosen places. */
export function segments(text: string, headings: Heading[], parts: TextPart[]) {
  const spans = parts.map((p) => spanOf(text, headings, p)).filter((s) => s != null).sort((a, b) => a[0] - b[0]);
  const out: { text: string; mark: boolean }[] = [];
  let at = 0;
  for (const [start, end] of spans) {
    if (end <= at) continue;
    out.push({ text: text.slice(at, Math.max(at, start)), mark: false }, { text: text.slice(Math.max(at, start), end), mark: true });
    at = end;
  }
  out.push({ text: text.slice(at), mark: false });
  return out;
}

export const selectedPart = (all: string, start: number, text: string): TextPart => ({
  text,
  before: all.slice(Math.max(0, start - 32), start),
  after: all.slice(start + text.length, start + text.length + 32),
});
