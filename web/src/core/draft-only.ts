// Whether a draft holds something which its job file cannot: then the page does
// not give it up for a file which merely writes the same.
import { condSQL } from "../steps/filter/logic.ts";
import { serialize } from "./model.ts";
import type { Graph } from "./types.ts";

/** Text of a value with its keys in order. */
const stable = (value: unknown) => JSON.stringify(value, (_, v) =>
  v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v);

/** A step as the draft has it, without the rows which say no more than the file does. */
function plain(step: any) {
  if (!step) return "";
  const { x: _x, y: _y, ...s } = step;
  if (s.type === "tidy" && s.build && !s.build.form && !s.build.edits.some((e: any) => e.drop && (e.name !== e.from || e.type))) delete s.build;
  if (s.type === "filter" && s.build) {
    const made = condSQL(s.build);
    if (!made.problem && made.sql === (s.condition ?? "")) delete s.build;
  }
  return stable(s);
}

/** ``page`` is what the draft holds, ``file`` what a page shows which opens the file. */
export function draftOnly(page: Graph, file: Graph): boolean {
  // A step which was put in and not finished, or dragged in and not connected.
  if (Object.values(page.N).some((n) => n.insert || n.placing)) return true;
  const mine = serialize(page, true), there = serialize(file, true);
  return Object.keys({ ...mine, ...there }).some((key) => plain(mine[key]) !== plain(there[key]));
}
