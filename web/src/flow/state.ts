// The figures and rows shown before a run: what was asked, how far it is, and
// which of it still belongs to the settings on the page.
import { view } from "../canvas/state.ts";
import { t } from "../core/i18n.ts";
import { runDate } from "../core/run.ts";
import { readData, request } from "../core/server.ts";
import { page, refresh } from "../core/session.ts";
import { getVersion, redraw, serialize, state } from "../core/store.ts";
import { read as recall, write as remember } from "../core/kept-in-browser.ts";

export interface FlowStep {
  /** The settings which this was calculated with. */
  signature: number;
  state: "ok" | "error" | "unfinished" | "blocked" | "deferred";
  /** False where an input was cut. There are no counts then, only `taken`. */
  whole?: boolean;
  rows?: number;
  taken?: number;
  account?: any;
  partner?: "whole" | "cut";
  unmatched?: number;
  columns_only?: boolean;
  bytes?: number;
  views?: string[];
  error?: string;
  short_error?: string;
  why?: string;
  by?: string;
}
export type Read = "auto" | "head" | "all";
export type Next = "preview" | "head" | "all" | "again" | "stop";

/** The rows which are read of a source which is cut (flow.py ROWS). */
export const HEAD = 1000;
export const LATE = 300;

export const flow = {
  seq: 0,
  asking: null as Read | null,
  /** The calculation took long enough to be shown. */
  shown: false,
  stopping: false,
  progress: null as { waiting: boolean; step: string | null; index: number; total: number; elapsed: number } | null,
  /** Steps which a calculation under way has finished. */
  done: Object.create(null) as Record<string, FlowStep>,
  read: "auto" as Read,
  scope: null as "head" | "all" | null,
  seen: 0,
  steps: Object.create(null) as Record<string, FlowStep>,
  /** Why there is no answer. */
  problem: "",
  /** Said once to a screen reader. */
  said: "",
};

// ---- which settings a figure belongs to ----
const numbers = new Map<string, number>();
const numberOf = (text: string) => {
  let id = numbers.get(text);
  if (!id) numbers.set(text, (id = numbers.size + 1));
  return id;
};
let drawn = -1, known: Record<string, number> = Object.create(null);
/** A number for the settings of each step and all before it. The same ones give the same number again. */
export function signatures(): Record<string, number> {
  if (drawn === getVersion()) return known;
  drawn = getVersion();
  const steps = serialize(), found: Record<string, number> = Object.create(null);
  const visit = (k: string): number => {
    if (found[k] !== undefined) return found[k];
    found[k] = 0; // A loop ends here.
    const { x, y, name, inputs, ...rest } = steps[k] as any;
    return (found[k] = numberOf(JSON.stringify([rest, inputs, inputs.map((d: string) => (steps[d] ? visit(d) : 0)), state.runDate])));
  };
  Object.keys(steps).forEach(visit);
  return (known = found);
}

/** The step whose rows a card stands for: a check and a table receive those of their input. */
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
export const isOld = (key: string) => {
  const step = stepOf(key);
  return !!step && step.signature !== signatures()[key];
};

/** The one thing which the button beside Run does now. */
export function nextAction(): Next {
  if (flow.asking) return flow.shown ? "stop" : (before ?? "preview");
  if (!state.flowing || !flow.scope || flow.problem) return "preview";
  const now = signatures();
  for (const [k, n] of Object.entries(state.N))
    if (!["chk", "load"].includes(n.t) && flow.steps[k]?.signature !== now[k]) return "preview";
  if (flow.read === "auto" && Object.values(flow.steps).some((s) => s.state === "deferred" && ["remote", "database", "document"].includes(s.why!))) return "head";
  return flow.scope === "head" ? "all" : "again";
}
let before: Next | null = null, stopFrom = 0;

export function press() {
  const next = nextAction();
  if (next === "stop") {
    // A second click of a double click is not meant for this.
    if (performance.now() - stopFrom > 500) void stop();
    return;
  }
  if (next === "preview" && !flow.asking) runDate.previewChoice = null;
  void calculate(next === "preview" ? (flow.read === "head" && state.flowing ? "head" : "auto") : next === "again" ? flow.read : next);
}

// ---- asking ----
/** One tab of the browser, also after it is loaded again. */
function tab() {
  let id = recall("sessionStorage", "icebrewerTab");
  if (!id) remember("sessionStorage", "icebrewerTab", (id = Math.random().toString(36).slice(2)));
  return id;
}
const ask = async (route: string, body: object) => readData(await request(route, { tab: tab(), ...body }));
const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));

const signed = (results: Record<string, any>, now: Record<string, number>) => {
  const found: Record<string, FlowStep> = Object.create(null);
  for (const k of Object.keys(results)) found[k] = { ...results[k], signature: now[k] };
  return found;
};

function ended(seq: number) {
  if (flow.seq !== seq) return;
  flow.asking = null;
  flow.shown = flow.stopping = false;
  flow.progress = null;
  flow.done = Object.create(null);
}

export async function calculate(read: Read) {
  if (state.busy || state.liveRun) return;
  before = flow.asking ? before : nextAction();
  const seq = (flow.seq = Math.max(Date.now(), flow.seq + 1));
  const first = !state.flowing;
  state.flowing = true;
  // The graph keeps its size when the panel comes: fitting it again would make the names too small to read.
  view.autoFit = false;
  // From here on the cards show this, not what Details last said.
  state.previewGraph = null;
  flow.asking = read;
  flow.shown = flow.stopping = false;
  flow.progress = null;
  flow.done = Object.create(null);
  flow.said = "";
  if (first) state.tab = state.tab === "main" && state.sel && state.N[state.sel]?.t !== "load" ? "cfg" : state.tab;
  redraw();
  let shownAt = 0, answered = false;
  setTimeout(() => {
    if (flow.seq !== seq || answered) return;
    flow.shown = true;
    shownAt = stopFrom = performance.now();
    if (read === "all") flow.said = t("flowStarted");
    redraw();
    void follow(seq, () => answered);
  }, LATE);
  let answer: any;
  // What the graph is now, and not once the answer is there.
  let now = signatures();
  try {
    const known = await refresh();
    if (flow.seq !== seq) return;
    if (!known) throw Error(state.alert || t("actionError"));
    now = signatures();
    const date = page.runDateFor("verify");
    answer = await ask("flow", { seq, read, job: state.job, revision: state.revision, steps: serialize(), run_date: state.runDate, ...(date ? { date } : {}) });
  } catch (error: any) {
    answer = { error: error.message };
  }
  answered = true;
  // Once shown it stays for a moment, or it would only flicker.
  if (shownAt) await pause(Math.max(0, LATE - (performance.now() - shownAt)));
  if (flow.seq !== seq || answer.superseded) return;
  const long = flow.shown;
  ended(seq);
  if (answer.results) {
    flow.steps = signed(answer.results, now);
    flow.scope = answer.scope;
    flow.seen = answer.seen;
    flow.read = read;
    flow.problem = "";
  } else if (!answer.stopped)
    flow.problem = answer.busy ? t("flowAfterRun") : answer.memory ? t("flowMemory") : answer.error || t("actionError");
  flow.said = answer.stopped ? t("flowStopped") : answer.results && (long || read === "all") ? t("flowDone") : flow.problem;
  redraw();
}

/** What is asked of the server while it calculates. */
async function follow(seq: number, answered: () => boolean) {
  const now = signatures();
  while (flow.seq === seq && flow.asking && !answered()) {
    const got = await ask("flow_state", {}).catch(() => null);
    if (flow.seq !== seq || !flow.asking || answered()) return;
    if (got?.running && got.seq === seq) {
      flow.progress = got;
      // Steps are only filled in one by one where all of the rows were asked for.
      if (flow.asking === "all") flow.done = signed(got.done, now);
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

export const rowsOf = (key: string, view: string) =>
  ask("flow_rows", { seen: flow.seen, key, view, limit: 200 });
