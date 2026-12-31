// A collect step is one card here and one step for each of its tables in a run.
// What the server says of those steps is put together under the card's name.
import { nodesOf } from "./model.ts";
import type { Steps } from "./types.ts";

const WORST = ["failed", "running", "blocked", "waiting", "skipped", "done"];
const rank = (r: any) => (WORST.indexOf(r.status) + 1 || WORST.length + 1);

function merged(parts: [string, any][]) {
  const records = parts.map(([, r]) => r);
  const worst = records.reduce((a, b) => (rank(b) < rank(a) ? b : a));
  const sum = (name: string) => (records.every((r) => r[name] == null) ? undefined : records.reduce((n, r) => n + (r[name] || 0), 0));
  const first = (name: string) => records.find((r) => r[name] != null)?.[name];
  const last = (name: string) => records.map((r) => r[name]).filter(Boolean).sort().at(-1);
  // Counts and samples of one table do not describe the step: they stay per table.
  const { preview, account, lineage, columns, ...one } = worst;
  return {
    ...one,
    ...Object.fromEntries(["rows", "added", "updated", "deleted", "duration"].map((name) => [name, sum(name)]).filter(([, v]) => v !== undefined)),
    error: first("error") ?? null,
    failure_code: first("failure_code"),
    committed: first("committed") ?? null,
    checks: records.flatMap((r) => r.checks || []),
    started: records.map((r) => r.started).filter(Boolean).sort()[0],
    finished: last("finished"),
    tables: Object.fromEntries(parts),
  };
}

/** Puts the records of the tables of each collect card under its own name, in place. */
export function foldSteps(N: Steps, record: Record<string, any> | null | undefined) {
  if (!record) return;
  for (const [key, step] of Object.entries(N)) {
    if (step.t !== "collect" || !step.tables?.length) continue;
    const parts = nodesOf(key, step).filter((node) => record[node]).map((node) => [node, record[node]] as [string, any]);
    if (!parts.length) continue;
    for (const [node] of parts) delete record[node];
    record[key] = merged(parts);
  }
  for (const r of Object.values<any>(record)) {
    const [card] = String(r?.blocked_by ?? "").split(".");
    if (N[card]?.t === "collect") r.blocked_by = card;
  }
}

/** The loads which are fed by a step, however many steps lie between. */
export function loadsFrom(N: Record<string, { t: string }>, E: [string, string, ...unknown[]][], key: string) {
  const found = new Set([key]);
  for (const from of found) for (const [a, b] of E) if (a === from) found.add(b);
  return Object.keys(N).filter((k) => found.has(k) && N[k].t === "load");
}

/** The loads which each collect step saves together: two tables or more, or none. */
export function savedTogether(N: Record<string, { t: string }>, E: [string, string, ...unknown[]][]) {
  return Object.keys(N).filter((key) => N[key].t === "collect").flatMap((key) => {
    const loads = loadsFrom(N, E, key);
    return loads.length > 1 ? [loads] : [];
  });
}
