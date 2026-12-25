// What the settings panels know about a step's inputs.
import { editorRead, onStale } from "./server.ts";
import { redraw, serialize, state } from "./store.ts";
import { nameMap } from "./values.ts";

export type Column = { name: string; type: string; example?: string; typeName?: string };
export type Info = {
  columns: Column[] | null; rows?: number; unknown?: boolean; loading?: boolean; deferred?: boolean; error?: string; old?: boolean;
};

/** The parents of a step, in input order. */
export const stepParent = (key: string, input = 0): string | undefined => state.E.filter((e) => e[1] === key)[input]?.[0];

/** Every setting that decides one input's rows. Answers are stored under it. */
export function stepSignature(key: string, input = 0) {
  const steps = serialize(), seen = new Set<string>();
  (function walk(k: string | undefined) {
    if (k === undefined || seen.has(k) || !steps[k]) return;
    seen.add(k);
    steps[k].inputs.forEach(walk);
  })(stepParent(key, input));
  return JSON.stringify([state.job, state.revision, key, input, state.runDate, [...seen].sort().map((k) => {
    const { x, y, name, ...step } = steps[k];
    return [k, step];
  })]);
}

/** mode "columns", "values" (column, search) or "count" (condition). Large and remote inputs answer {deferred:true} unless load is true. */
export const stepAsk = <T = any>(key: string, body: Record<string, unknown>, input = 0) =>
  editorRead<T>("step_input", { job: state.job, revision: state.revision, steps: serialize(), key, input, ...body });

const infos = new Map<string, Info>();
/** Columns of an input. Returns what is known now; the page is told again when an answer differs. */
export function stepInfo(key: string, input = 0, load = false): Info {
  const signature = stepSignature(key, input);
  let info = infos.get(signature);
  if (info && !load && !info.old) return info;
  if (info?.loading) return info;
  info ??= { columns: null };
  info.old = false;
  info.loading = true;
  infos.set(signature, info);
  const parent = stepParent(key, input)!;
  const found = info;
  (async () => {
    const known = () => JSON.stringify([found.columns, found.rows, found.error, found.unknown]);
    const before = known();
    const data = await stepAsk(key, { mode: "columns", load }, input).catch((e) => ({ error: e.message }) as any);
    found.deferred = !!data.deferred;
    found.error = data.error;
    found.rows = data.rows;
    let columns: Column[] | undefined = data.columns, samples = data.examples;
    if (!columns) {
      // Too large or remote to read unasked: use what is already known.
      const schema = await editorRead("schema", { steps: serialize(), key }).catch(() => null);
      columns = schema?.inputs?.[parent];
      const row = state.N[parent]?.record?.preview?.[0];
      samples = row && nameMap(Object.entries(row).filter(([, v]) => v != null && typeof v !== "object").map(([k, v]) => [k, String(v).slice(0, 40)]));
    }
    // A large input read once on request keeps its columns.
    found.columns = columns?.length ? columns.map((c) => ({ ...c, example: samples?.[c.name] })) : data.deferred ? found.columns : null;
    found.unknown = !found.columns;
    found.loading = false;
    if (known() !== before || load) redraw();
  })();
  return info;
}
/** For a column list: the read ended without the columns, and this asks again. */
export function askColumnsAgain(key: string): (() => void) | undefined {
  if (!stepParent(key)) return undefined;
  const info = stepInfo(key);
  if (info.columns || info.loading) return undefined;
  return () => {
    stepInfo(key, 0, true);
    redraw();
  };
}
onStale(() => {
  for (const info of infos.values()) info.old = true;
  redraw();
});

/** Set by the step frame: whether a step is unfinished. */
export const unfinished = { check: (_key: string): boolean => false };

/** The first unfinished step before this one. */
export function unfinishedBefore(key: string, seen = new Set<string>()): string | undefined {
  for (const [from, to] of state.E) {
    if (to !== key || seen.has(from) || !state.N[from]) continue;
    seen.add(from);
    const n = state.N[from];
    // Until its input has been read, an aggregate without a calculation passes the check.
    const bare = n.t === "agg" && !n.build && !n.metricMap && !n.c[1][1].trim();
    const found = unfinishedBefore(from, seen) || (bare || unfinished.check(from) ? from : undefined);
    if (found) return found;
  }
}
