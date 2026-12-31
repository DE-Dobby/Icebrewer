// What no table takes yet. Save and Run wait until it is connected: a check
// which stands aside fails the run, and a new step aside is left out of it
// without a word. A step which the opened file already has aside stays as it
// was: such a job ran before, and is asked about when it runs.
import { inputsOf, unwired } from "./graph.ts";
import type { Graph } from "./types.ts";

/** The steps which the job as opened has and no table of it takes. */
function asideBefore(baseline: string | null): Set<string> {
  let steps: Record<string, { type?: string; inputs?: string[] }> = {};
  try {
    steps = JSON.parse(baseline ?? "{}");
  } catch {
    // Not a graph: every step is as new.
  }
  const entries = Object.entries(steps).filter(([key]) => !key.startsWith("$"));
  const used = new Set(entries.filter(([, s]) => s.type === "load" || s.type === "check").map(([key]) => key));
  for (let size = -1; size !== used.size; ) {
    size = used.size;
    for (const key of used) for (const input of steps[key]?.inputs ?? []) used.add(input);
  }
  return new Set(entries.map(([key]) => key).filter((key) => !used.has(key)));
}

export interface Aside { key: string; check: boolean }

export function notConnected(graph: Graph, baseline: string | null): Aside[] {
  const { N, E } = graph;
  // One which is being put on a line, or waits for its place, is said of by itself.
  const checks = Object.keys(N).filter((k) => N[k].t === "chk" && !N[k].insert && N[k].placing !== "?" &&
    inputsOf(E, k).length && !E.some(([a, b]) => a === k && N[b].t === "load"));
  const before = asideBefore(baseline), loose = unwired(graph).filter((k) => !before.has(k));
  // The end of a chain is what is connected: the steps before it come along.
  const ends = loose.filter((k) => !E.some(([a]) => a === k));
  return [...checks.map((key) => ({ key, check: true })), ...ends.map((key) => ({ key, check: false }))];
}

/** The tables before which a check which stands aside can go. */
export const tablesForCheck = ({ N, E }: Graph) => Object.keys(N).filter((k) => N[k].t === "load" && !E.some(([a, b]) => b === k && N[a].t === "chk") &&
  E.some(([, b]) => b === k));
