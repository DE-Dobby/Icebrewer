// The header of a CSV: which line it is, what that writes into the job and what
// has changed since. Drawn by HeaderBox.tsx.
import { fill, t } from "../../core/i18n.ts";
import { edit } from "../../core/store.ts";
import type { Step } from "../../core/types.ts";
import { num } from "../../core/values.ts";

export interface Line { line: number; text: string; fields: string[]; usable: boolean }
/** What the server says of the first lines. `found` and `missing` are for the names of the job. */
export interface Top {
  file: string; several: boolean; first: number; width: number;
  guess: number | null; found: number | null; missing: string[]; lines: Line[]; stopped?: boolean;
}

/** The setting as the step holds it: "" the first line, "true", "false" or the names. */
export type Header = string | string[];
export const headerOf = (n: Step) => n.c[4][1] as unknown as Header;
export const namesOf = (header: Header) => (Array.isArray(header) ? header : null);

/** The line which is read as the header, or would be. `clicked` is a choice not in the job. */
export function chosenLine(top: Top, header: Header, clicked: number | null) {
  if (header === "false") return null;
  return clicked ?? (Array.isArray(header) ? top.found ?? top.guess : top.guess);
}
/** What choosing a line writes. The first line of a plain file needs no names. */
export const headerFor = (top: Top, line: Line, header: Header): Header =>
  line.line === top.first && !Array.isArray(header) ? (header === "true" ? header : "") : line.fields;

/** A line above which has all these names. A run would take that one. */
export const lineAbove = (top: Top, line: Line) =>
  top.lines.find((x) => x.line < line.line && line.fields.every((name) => x.fields.includes(name)));

/** Why this choice cannot be read. */
export function headerFault(top: Top, header: Header, line: Line | undefined) {
  if (header === "false")
    return top.lines.find((x) => x.line === top.first)?.fields.length === top.width ? "" : t("headerlessTitles");
  const above = line?.usable && lineAbove(top, line);
  if (above) return fill(t("headerAbove"), { n: num(above.line) });
  if (!line || line.usable) return "";
  return line.fields.length === top.width ? t("headerNames") : t("headerWidth");
}

/** The names which went and those which came, where one went. */
export function headerChange(before: string[], now: string[]) {
  const gone = before.filter((x) => !now.includes(x)), added = now.filter((x) => !before.includes(x));
  return gone.length ? { gone, added } : null;
}

/** The types of the columns which a line has. Those of names it lacks go to `aside`, and come back with the name. */
export function typesFor(types: Record<string, string>, aside: Record<string, string>, before: string[], now: string[]) {
  const kept: Record<string, string> = Object.create(null);
  for (const [name, type] of Object.entries(aside)) if (now.includes(name)) kept[name] = type;
  for (const [name, type] of Object.entries(types)) {
    if (before.includes(name) && !now.includes(name)) aside[name] = type;
    else kept[name] = type;
  }
  return kept;
}

/** What the open box holds for the step: a fault, or a line it proposes. `reading` ends once the lines are shown. */
export const box: { step: Step | null; fault: string; proposed: Header | null; reading: Promise<void> | null } =
  { step: null, fault: "", proposed: null, reading: null };

export const writeHeader = (n: Step, header: Header) => edit(() => void ((n.c[4] as any)[1] = header));
export const headerProblem = (_key: string, n: Step) =>
  box.step === n && box.fault ? { selector: '[data-c="4"]', message: box.fault } : undefined;
const LONGEST_WAIT = 3000;
/** Finish step may come before the first lines of a file whose path was just given. It says no where
 * these propose a line: nobody has seen it yet, and the next click takes it. */
export function headerRead(n: Step) {
  return box.step === n && box.reading ? untilRead(n) : undefined;
}
async function untilRead(n: Step) {
  const seen = JSON.stringify(box.proposed);
  const late = new Promise<true>((done) => setTimeout(() => done(true), LONGEST_WAIT));
  while (box.step === n && box.reading) if (await Promise.race([box.reading, late])) return true;
  return !(box.step === n && box.proposed) || JSON.stringify(box.proposed) === seen;
}
export function finishHeader(_key: string, n: Step) {
  if (box.step === n && box.proposed) writeHeader(n, box.proposed);
}
