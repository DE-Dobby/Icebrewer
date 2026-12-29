// What the last run said of the steps, kept beside the job which ran. A step
// shows it again whenever it, and everything before it, is as it was then: after
// Cancel, after Undo, or with the old value typed back. Where a card stands and
// what it is called change nothing of what it did.
import { codeFiles } from "./code-files.ts";
import { graphKey, state } from "./store.ts";

const SHOWN = ["record", "v", "r", "h", "error", "sn", "cur"] as const;
let kept: {
  run?: string;
  graph: string;
  steps: Record<string, { fields: Record<string, unknown>; mark?: string }>;
  written: Set<string>;
  receipt: unknown;
  notice: string;
} | null = null;

const latest = () => state.runs[0]?.run_id + " " + state.runs[0]?.status;

/** The steps of `now` which do the same as they did in `then`. */
export function unchanged(then: string, now: string): Set<string> {
  const before = JSON.parse(then), after = JSON.parse(now);
  const does = (graph: any, key: string) => {
    const { x, y, name, ...rest } = graph[key];
    return JSON.stringify(rest);
  };
  const known = new Map<string, boolean>();
  const same = (key: string): boolean => {
    if (!known.has(key)) {
      known.set(key, false);
      known.set(key, Object.hasOwn(before, key) && Object.hasOwn(after, key) && does(before, key) === does(after, key)
        && (after[key].inputs ?? []).every(same));
    }
    return known.get(key)!;
  };
  // The run date is read by every step.
  if (JSON.stringify(before.$run_date) !== JSON.stringify(after.$run_date)) return new Set();
  return new Set(Object.keys(after).filter((key) => key !== "$run_date" && same(key)));
}

/** A Python step whose code is typed and not saved does not do what it did. */
export function withTyped(graph: string, unsaved: (code: string) => boolean): string {
  const steps = JSON.parse(graph);
  for (const step of Object.values<any>(steps)) if (step.type === "python" && unsaved(step.code)) step.typed = true;
  return JSON.stringify(steps);
}

/** Call once the reply of a run, or of opening, is on the cards. `graph` is the
    job which it speaks of. */
export function keepResults(graph: string) {
  // "changed" stands for a file which this page no longer holds.
  if (!graph.startsWith("{")) return forgetResults();
  kept = {
    run: latest(),
    graph,
    steps: Object.fromEntries(Object.entries<any>(state.N).map(([key, n]) =>
      [key, { fields: Object.fromEntries(SHOWN.filter((name) => name in n).map((name) => [name, n[name]])), mark: state.S[key] }])),
    written: state.written,
    receipt: state.receipt,
    notice: state.notice,
  };
}

export const forgetResults = () => void (kept = null);

/** After an edit took the results off the cards: puts back what still holds. */
export function showResults() {
  if (!kept || kept.run !== latest()) return;
  const now = withTyped(graphKey(), codeFiles.unsaved), same = unchanged(kept.graph, now);
  for (const key of same) {
    const step = kept.steps[key], node = state.N[key] as any;
    if (!step || !node) continue;
    Object.assign(node, step.fields);
    delete node.previousError;
    if (step.mark !== undefined) state.S[key] = step.mark;
  }
  // What is said of the whole run holds only for the whole job.
  if (same.size === Object.keys(state.N).length && same.size === Object.keys(kept.steps).length) {
    state.written = kept.written;
    state.receipt = kept.receipt as typeof state.receipt;
    state.notice = kept.notice;
  }
}
