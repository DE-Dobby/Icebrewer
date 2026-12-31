// What a run page says of a collect step: its tables as one card, the rounds it
// read and what it did to each table.
import { savedTogether } from "../core/fold.ts";

export interface Round {
  round: number;
  state: "running" | "saved" | "nothing_new" | "failed";
  started: string;
  finished?: string;
  label?: string | null;
  more?: boolean;
  tables: Record<string, { added: number; updated: number; deleted: number; rows: number }>;
}

interface FlowStep { key: string; kind: string; name: string; inputs: string[]; table?: string }

/** What the editor calls a step which the job gave no name: the drawing and
 * the sentences say it, not the key which the run keeps it by. */
export function stepTitle(flow: FlowStep[], key: string, named: { code: string; check: string }) {
  const s = flow.find((x) => x.key === key);
  if (!s || s.name !== s.key) return s?.name;
  return s.kind === "chk" ? named.check : s.kind === "collect" ? named.code : s.name;
}

/** The flow with one card for the nodes of each collect step. */
export function cards<S extends FlowStep>(flow: S[], steps: Record<string, { collect?: string; rows?: number | null }>, named: string, check: string) {
  const card = (key: string) => (flow.some((s) => s.key === key && s.kind === "collect") ? steps[key]?.collect ?? key.split(".")[0] : key);
  const found = new Map<string, S & { rows?: number }>();
  for (const s of flow) {
    const key = card(s.key), inputs = [...new Set(s.inputs.map(card))];
    if (s.kind !== "collect") found.set(key, { ...s, inputs, name: s.kind === "chk" && s.name === s.key ? check : s.name });
    else {
      const rows = (found.get(key)?.rows ?? 0) + (steps[s.key]?.rows ?? 0);
      found.set(key, { ...s, key, inputs, rows, name: s.name === s.key ? named : s.name });
    }
  }
  return [...found.values()];
}

export function together(flow: FlowStep[]) {
  const N = Object.fromEntries(flow.map((s) => [s.key, { t: s.kind }]));
  return savedTogether(N, flow.flatMap((s) => s.inputs.map((from) => [from, s.key] as [string, string])))[0] ?? [];
}

export interface Replaced {
  column: string;
  value: string;
  added: number;
  removed: number;
  above: number;
  highest_before: string | null;
  lowest?: string | null;
  highest?: string | null;
  /** Rows of the whole table after the load. */
  table_rows?: number | null;
  /** How many values of the column went, came, and came above what was there. */
  distinct?: { removed: number; added: number; above: number };
}

/** What stands again and what is new: in rows, and in values of the column. */
export function replacedRows(replaced?: Replaced | null) {
  if (!replaced) return null;
  const first = replaced.highest_before == null;
  const split = (added: number, above: number) => ({ again: first ? 0 : added - above, fresh: first ? added : above });
  const d = replaced.distinct;
  return { removed: replaced.removed, ...split(replaced.added, replaced.above), values: d ? split(d.added, d.above) : null };
}

/** Whether rows stayed below the value from which the table was written again. */
export const keptBelow = (r: Replaced) => r.lowest != null && r.lowest !== r.value && r.highest_before != null;

/** The parts of the ruler, each with its share of it and the value which it
 * begins with. */
export function scale(column: Replaced, counted: { again: number; fresh: number }) {
  const before = column.highest_before as unknown;
  const next = typeof before === "number" && Number.isInteger(before) ? before + 1 : before;
  const start = keptBelow(column) ? column.value : column.lowest;
  const parts: [string, number, unknown][] = [];
  if (keptBelow(column)) parts.push(["kept", 2, column.lowest]);
  if (counted.again) parts.push(["again", 1, start]);
  if (counted.fresh) parts.push(["fresh", 2, counted.again ? next : start]);
  return parts;
}
