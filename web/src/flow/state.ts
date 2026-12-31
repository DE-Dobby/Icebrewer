// The figures and rows shown before a run: what was asked, how far it is, and
// which step the preview window stands on.
import { proposals } from "../core/proposals.ts";
import { fill, t } from "../core/i18n.ts";
import { has } from "../core/can.ts";
import { codeFiles } from "../core/code-files.ts";
import { read as recall, write as remember } from "../core/kept-in-browser.ts";
import { askPython } from "../core/python-ask.ts";
import { runDate } from "../core/run.ts";
import { readData, request } from "../core/server.ts";
import { checkNewTables, page, refresh, waitedFor } from "../core/session.ts";
import { configuration, graphKey, redraw, serialize, state } from "../core/store.ts";

export interface FlowStep {
  state: "ok" | "error" | "unfinished" | "blocked" | "deferred";
  /** False where an input was cut. There are no counts then, only `taken`. */
  whole?: boolean;
  rows?: number;
  columns?: number;
  taken?: number;
  account?: any;
  partner?: "whole" | "cut";
  unmatched?: number;
  columns_only?: boolean;
  bytes?: number;
  /** What there is to see, and of how many rows where that is known. */
  views?: Record<string, number | null>;
  error?: string;
  short_error?: string;
  why?: string;
  by?: string;
  checks?: any[];
  // Of a table: what its comparison says.
  comparison?: any;
  summary?: any[];
  current?: number;
  incoming?: number;
  after?: number;
  replaced?: number;
  new_table?: boolean;
  // Of a table under new_columns: add, what the load changes in its columns.
  new_columns?: { name: string; type: string }[];
  empty_rows?: number;
  widened_columns?: { column: string; before: string; after: string }[];
  empty_columns?: string[];
  day?: { column: string; date: string; now: number; after: number };
  differences?: Record<string, { incoming: string | null; target: string | null }>;
  files?: Record<string, string[]>;
  documents?: any;
  unreadable?: any[];
  repeated?: boolean;
  /** Of an upsert whose key stands twice: the rows one per key would drop, and whether the table has it too. */
  duplicate?: { extra: number; table: boolean };
  /** Of a table whose source reads only changed rows. */
  incremental?: { column: string; type: string; since: string | null; overlap: number; read: number | null; joined: boolean };
}
export type Read = "auto" | "head" | "all";
export interface Options { key: string; tolerance: string; against: string }

/** The rows which are read of a source which is cut (flow.py ROWS). */
export const HEAD = 1000;
/** What takes longer than this is shown as a calculation. */
export const LATE = 300;

const empty = () => ({
  read: "auto" as Read,
  scope: null as "head" | "all" | null,
  seen: 0,
  steps: Object.create(null) as Record<string, FlowStep>,
  /** What is wrong with no step in particular. */
  errors: [] as string[],
  /** The graph and the last run which this was calculated for. */
  graph: "",
  run: undefined as string | undefined,
  day: null as any,
  /** The settings which this was calculated with, and when. */
  config: "",
  readAt: 0,
  /** The server's mark of the code and files which were read. */
  stamp: "",
});
export const flow = {
  open: false,
  /** The graph which the window was opened on. */
  at: "",
  /** Counts the openings, so that each starts at its own step. */
  opened: 0,
  step: null as string | null,
  view: null as string | null,
  options: { key: "", tolerance: "0", against: "" } as Options,
  seq: 0,
  asking: null as Read | null,
  /** The last run as the calculation began. */
  after: "",
  /** The calculation took long enough to be shown. */
  shown: false,
  progress: null as { waiting: boolean; step: string | null; index: number; total: number; elapsed: number } | null,
  /** Steps which a calculation under way has finished. */
  done: Object.create(null) as Record<string, FlowStep>,
  /** Why there is no answer. */
  problem: "",
  /** Said once to a screen reader. */
  said: "",
  ...empty(),
};

/** The step whose rows a table or a check receives. */
export function sourceOf(key: string): string | undefined {
  const seen = new Set<string>();
  while (["chk", "load"].includes(state.N[key]?.t) && !seen.has(key)) {
    seen.add(key);
    const above = state.E.find((e) => e[1] === key)?.[0];
    if (above === undefined) return undefined;
    key = above;
  }
  return state.N[key] ? key : undefined;
}
export const stepOf = (key: string): FlowStep | undefined => flow.done[key] ?? flow.steps[key];

/** What is left to ask for: the first rows of what was not read, or all of them. */
export function offers(): Read[] {
  if (!flow.scope || flow.read === "all") return [];
  const waits = Object.values(flow.steps).filter((s) => s.state === "deferred").map((s) => s.why!);
  const head = flow.read === "auto" && waits.some((why) => ["remote", "database", "document"].includes(why));
  const all = flow.scope === "head" || waits.some((why) => !["nothing_new", "no_new_files", "already_loaded", "no_table"].includes(why));
  return [...(head ? ["head" as const] : []), ...(all ? ["all" as const] : [])];
}

/** The tables first, then what is read, then what is made of it: each in the order of the graph. */
export function groups(): { name: string; keys: string[] }[] {
  const order: string[] = [], seen = new Set<string>();
  const visit = (k: string) => {
    if (seen.has(k) || !state.N[k]) return;
    seen.add(k);
    state.E.filter((e) => e[1] === k).forEach((e) => visit(e[0]));
    order.push(k);
  };
  Object.keys(state.N).forEach(visit);
  const reads = ["file", "db", "ice"];
  return [
    { name: t("table"), keys: order.filter((k) => state.N[k].t === "load") },
    { name: t("collect"), keys: order.filter((k) => reads.includes(state.N[k].t)) },
    { name: t("transform"), keys: order.filter((k) => state.N[k].t !== "load" && !reads.includes(state.N[k].t)) },
  ].filter((group) => group.keys.length);
}

// ---- the window ----
/** The page may fetch the window only now (editor/preview.tsx). */
export const view = { fetched: () => Promise.resolve(true) };
let opening = false;
/** Opens on the step it was asked for, or on the first table. */
export async function open(step?: string, date: string | null = null) {
  // A preview calculates the steps of the page: of who may change the job.
  if (!has("jobs.edit")) return;
  // The dialog says that it was closed a moment after it is gone.
  if (flow.open && !page.dialogOpen()) closed();
  // A window opened over that check left the question it asks without effect.
  if (page.checking()) {
    state.alert = t("actionBusy");
    return redraw();
  }
  if (state.busy || state.liveRun || opening || flow.open || page.focusDate()) return;
  proposals.take();
  opening = true;
  if (codeFiles.naming.size) await codeFiles.named();
  // The window stands before anything is calculated, so that a question which
  // the calculation asks opens over it and not under it.
  if (!(await view.fetched())) {
    opening = false;
    return;
  }
  // Behind the window the page is not read anew, so what changed on the disk comes first.
  waitedFor(true);
  let known = false;
  try { known = await refresh(); }
  finally {
    waitedFor(false);
    opening = false;
  }
  if (!known || page.dialogOpen()) {
    if (!page.dialogOpen()) state.alert ||= t("actionError");
    return redraw();
  }
  // A table which is to be made and is there already is said in the window.
  await checkNewTables();
  flow.open = true;
  flow.at = graphKey();
  flow.opened++;
  state.alert = "";
  flow.step = step ?? Object.keys(state.N).find((k) => state.N[k].t === "load") ?? groups()[0]?.keys[0] ?? null;
  flow.view = null;
  flow.said = "";
  // What took a while to calculate is not thrown away.
  if (flow.read === "all" && !flow.problem && !date && flow.graph === graphKey() && flow.run === state.runs[0]?.run_id) return redraw();
  if (flow.graph !== graphKey()) Object.assign(flow, empty());
  flow.options = { key: "", tolerance: "0", against: "" };
  runDate.previewChoice = date;
  void calculate("auto");
}
/** The rows of the steps for the strip under the canvas, without the window.
    They are calculated once for all steps, and kept until a setting changes. */
export async function readRows() {
  if (state.busy || state.liveRun || flow.asking || page.focusDate()) return;
  if (flow.graph !== graphKey()) Object.assign(flow, empty());
  flow.options = { key: "", tolerance: "0", against: "" };
  runDate.previewChoice = null;
  await calculate("auto");
}
/** The calculation which was made of the settings as they are now. */
/** The settings and the code which rows are read with. SQL stands in the
    settings; code of its own file is counted as it changes. */
const sampleKey = () => configuration() + "#" + codeFiles.version;
export const sampled = () => !!flow.config && flow.config === sampleKey();
export function closed() {
  flow.open = false;
  void stop();
  redraw();
}
export function show(step: string, view: string | null = null) {
  flow.step = step;
  flow.view = view;
  redraw();
}

// ---- asking ----
/** The last run, which has the same ID again when it was resumed. */
export function lastRun() {
  const run = state.runs[0];
  return run ? [run.run_id, run.started, run.status].join(" ") : "";
}
/** One tab of the browser, also after it is loaded again. */
export function tab() {
  let id = recall("sessionStorage", "icebrewerTab");
  if (!id) remember("sessionStorage", "icebrewerTab", (id = Math.random().toString(36).slice(2)));
  return id;
}
const ask = async (route: string, body: object) => readData(await request(route, { tab: tab(), ...body }));
const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));

function ended(seq: number) {
  if (flow.seq !== seq) return;
  flow.asking = null;
  flow.shown = false;
  flow.progress = null;
  flow.done = Object.create(null);
}

export async function calculate(read: Read, asked = false): Promise<void> {
  const seq = (flow.seq = Math.max(Date.now(), flow.seq + 1));
  flow.asking = read;
  flow.after = lastRun();
  flow.shown = false;
  flow.progress = null;
  flow.done = Object.create(null);
  flow.said = flow.problem = "";
  redraw();
  let shownAt = 0, answered = false;
  setTimeout(() => {
    if (flow.seq !== seq || answered) return;
    flow.shown = true;
    shownAt = performance.now();
    flow.said = t("flowStarted");
    redraw();
    void follow(seq, () => answered);
  }, LATE);
  const graph = graphKey(), config = sampleKey();
  let answer: any;
  try {
    const date = page.runDateFor("preview"), { key, tolerance, against } = flow.options;
    answer = await ask("flow", {
      seq, read, job: state.job, revision: state.revision, steps: serialize(), run_date: state.runDate,
      key: key.trim(), tolerance, against: against.trim(), ...(date ? { date } : {}), ...(!asked && { ask_python: true }),
    });
  } catch (error: any) {
    answer = { error: error.message };
  }
  answered = true;
  if (answer.python_ask && flow.seq === seq) {
    ended(seq);
    redraw();
    try {
      if (await askPython(answer.python_ask)) return calculate(read, true);
    } catch (e) {
      state.alert = (e as Error).message;
    }
    // The window's own closing says that it is closed.
    (document.getElementById("report") as HTMLDialogElement | null)?.close();
    return;
  }
  // Once shown it stays for a moment, or it would only flicker.
  if (shownAt) await pause(Math.max(0, LATE - (performance.now() - shownAt)));
  if (flow.seq !== seq || answer.superseded) return;
  const long = flow.shown;
  ended(seq);
  // Where the table itself holds a key twice, the advice to remove duplicates would not help.
  for (const [k, r] of Object.entries<any>(answer.results ?? {}))
    if (r.duplicate?.table && state.N[k]) r.error = fill(t("dupHeld"), { columns: state.N[k].c[2]?.[1] ?? "" });
  if (answer.results)
    Object.assign(flow, {
      steps: Object.assign(Object.create(null), answer.results), scope: answer.scope, seen: answer.seen, read,
      errors: answer.errors ?? [], graph, config, readAt: Date.now(), stamp: answer.stamp ?? "", run: state.runs[0]?.run_id, day: answer.run_date ?? null,
    });
  else if (!answer.stopped)
    flow.problem = answer.conflict ? t("fileChanged") : answer.busy ? t("flowAfterRun") : answer.memory ? t("flowMemory") : answer.error || t("actionError");
  flow.said = answer.stopped ? t("flowStopped") : answer.results && long ? t("flowDone") : flow.problem;
  redraw();
}

/** The window can be open while the job runs. What it compared with the tables is old then. */
export function ran() {
  if (flow.open && flow.after !== lastRun()) void calculate(flow.asking ?? "auto");
}

/** What is asked of the server while it calculates. */
async function follow(seq: number, answered: () => boolean) {
  while (flow.seq === seq && flow.asking && !answered()) {
    const got = await ask("flow_state", {}).catch(() => null);
    if (flow.seq !== seq || !flow.asking || answered()) return;
    if (got?.running && got.seq === seq) {
      flow.progress = got;
      flow.done = Object.assign(Object.create(null), got.done);
      redraw();
    }
    await pause(500);
  }
}

/** The page goes back at once. The server ends at its next check. */
export async function stop() {
  const seq = flow.seq;
  if (!flow.asking) return;
  ended(seq);
  // Its answer is not waited for any more.
  flow.seq++;
  flow.said = t("flowStopped");
  redraw();
  await ask("flow_stop", { seq }).catch(() => null);
}

export interface Rows {
  gone?: boolean;
  error?: string;
  total: number | null;
  whole: boolean;
  /** `was` is the type in the table now, or null for a column which it lacks. */
  columns: { name: string; type: string; was?: string | null; gone?: boolean; facts?: { empty: number; range?: [string, string]; top?: [string, number]; distinct?: number } }[];
  rows: (string | null)[][];
  /** What happens to each row, or the rule it breaks. */
  marks?: string[];
  /** The values before, by column. */
  was?: (Record<number, string | null> | null)[];
}
/** The rows of a step, from the calculation which its figures are of. */
export const seenOf = (key: string) => (flow.done[key] ? flow.seq : flow.seen);
export const rowsOf = (key: string, view: string, seen: number): Promise<Rows> =>
  ask("flow_rows", { seen, key, view, limit: 600 });
