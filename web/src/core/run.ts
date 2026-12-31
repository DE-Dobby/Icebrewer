// Starting and resuming a run, with the question before rows are appended again.
// A port of startRun and resumeRun of studio.html and the run part of run-date.html.
import { fill, t } from "./i18n.ts";
import { readData, request } from "./server.ts";
import { closeWide, codeFiles } from "./code-files.ts";
import { forget, gate as rangeGate } from "../ui/range.ts";
import type { Asked, Given } from "../steps/collect/NewTables.tsx";
import { canResume, resumeReason, uncertainTables } from "./outcome.ts";
import { proposals } from "./proposals.ts";
import { action, page, refresh, waitedFor } from "./session.ts";
import { collected, leadsTo, placesFor, reach, unwired } from "./graph.ts";
import { wire } from "./insert.ts";
import { notConnected } from "./loose.ts";
import { graphKey, opens, redraw, serialize, state } from "./store.ts";
import { askPython } from "./python-ask.ts";

export interface Confirm {
  button: string;
  risk: string;
  resume: boolean;
  cancel: () => void;
  start: () => void;
  resumeInstead: () => void;
}
export const confirmation: { open: Confirm | null } = { open: null };

/** Steps whose rows no table takes: asked before a run, which would leave them out without a word. */
export interface Unwired {
  lines: string[];
  places: { label: string; put: () => void }[];
  cancel: () => void;
  run: () => void;
}
export const unwiredQuestion: { open: Unwired | null } = { open: null };

function askUnwired(run: (wired: boolean) => unknown, opener: HTMLElement | null) {
  const loose = unwired(state), { N, E } = state;
  const ends = loose.filter((k) => !E.some(([a]) => a === k));
  // A step which has to be connected first is said by the run itself.
  if (!ends.length || state.busy || state.liveRun || Object.values(N).some((n) => n.insert) || notConnected(state, state.baseline).length) return false;
  if (page.focusMissing()) return true;
  const graph = graphKey();
  const close = () => {
    unwiredQuestion.open = null;
    redraw();
  };
  const then = (fn: () => unknown) => () => {
    close();
    if (graph !== graphKey() || state.busy || state.liveRun) return say(state.liveRun ? t("jobRunning") : t("stale"));
    void fn();
  };
  const places = ends.map((k) => placesFor(state, k)), several = ends.length > 1;
  unwiredQuestion.open = {
    lines: ends.map((k, i) => {
      const [place] = places[i], name = N[k].n;
      if (!place) return fill(t("unwiredOnly"), { name });
      const tables = Object.keys(N).filter((x) => N[x].t === "load" && places[i].some(({ b }) => reach(E, b, x))).map((x) => N[x].n);
      return fill(t("unwiredRows"), { name, table: tables.join(", "), source: N[place.a].n });
    }),
    places: places.flatMap((all, i) => all.map((place) => ({
      label: fill(t(several ? "unwiredPlaceOf" : "unwiredPlace"), { name: N[ends[i]].n, table: leadsTo(state, place.b) }),
      put: then(async () => {
        if (await wire(place)) await run(false);
      }),
    }))),
    cancel: () => { close(); opener?.focus(); },
    run: then(() => run(true)),
  };
  redraw();
  return true;
}

/** Run date: asked before a run. Set by the run date part; null means cancelled. */
export const runDate = {
  choice: null as string | null,
  preview: null as string | null,
  previewChoice: null as string | null,
  ask: null as null | ((opener: HTMLElement | null) => Promise<string | null>),
};
page.runDateFor = (op) => {
  if (op === "preview")
    return (runDate.preview = state.runDate ? runDate.previewChoice || shifted(state.runDate) : null);
  return op === "run" && state.runDate ? runDate.choice : null;
};
/** The date a run started now would use. */
export function shifted(rule: { days_ago?: number; timezone?: string }) {
  const options: Intl.DateTimeFormatOptions = { year: "numeric", month: "2-digit", day: "2-digit", timeZone: rule.timezone || "UTC" };
  let format;
  try { format = new Intl.DateTimeFormat("en-CA", options); }
  catch { format = new Intl.DateTimeFormat("en-CA", { ...options, timeZone: "UTC" }); }
  return new Date(Date.parse(format.format(new Date()) + "T00:00:00Z") - (rule.days_ago || 0) * 86400000).toISOString().slice(0, 10);
}

/** A table which a run replaces and is asked about. Its numbers only fill the dialog. */
export interface FullTable {
  table: string;
  reason: "changed" | "date" | "range" | "unknown";
  current?: number | null;
  others: string[];
  numbers: "counting" | "known" | "unknown";
  before?: number;
  after?: number;
  /** When the sample was read which the numbers are of. */
  at?: number;
}
export interface Change { name?: string; kind: "value" | "code" | "changed" | "added" | "removed" | "date" | "rule"; field?: string; before?: any; after?: any }
export interface Days { count: number; last: string }
export interface FullAsk {
  first: boolean;
  changes: Change[];
  tables: FullTable[];
  scheduled: boolean;
  opener: HTMLElement | null;
  days?: Days;
  answer: (run: boolean) => void;
}
export const fullQuestion: { open: FullAsk | null } = { open: null };
/** The rows of a table as the strip below the graph has them, where they were
 * read with these settings, this date and these files. Set by editor/SaveRun.tsx. */
export const strip = { read: (_table: string, _date: string | null, _stamp: string): { before: number; after: number; at: number } | null => null };
/** A count which takes longer is left, and the run alone can tell. */
const PATIENCE = 20000;
let stopCheck: (() => void) | null = null;
export const runChecking = () => !!stopCheck;
export const stopChecking = () => stopCheck?.();

const checkTab = "run-" + Math.random().toString(36).slice(2);
async function answered(body: object, signal?: AbortSignal): Promise<any> {
  return readData(await request("flow", { tab: checkTab, read: "auto", job: state.job, revision: state.revision, steps: serialize(), run_date: state.runDate, key: "", tolerance: "0", against: "", ...body }, { signal }));
}

/** Fills an open question with its rows. The question does not wait for this. */
async function count(ask: FullAsk, checked: object, date: string | null, stamp: string | null, transformOnly: boolean, abort: AbortController) {
  const seq = Date.now(), late = setTimeout(() => abort.abort(), PATIENCE);
  const found = (await answered({ seq, date: date ?? undefined, check: { ...checked, numbers: true, tables: ask.tables.map((x) => x.table) } }, abort.signal).catch(() => null))?.numbers;
  clearTimeout(late);
  if (abort.signal.aborted) void request("flow_stop", { tab: checkTab, seq }).catch(() => {});
  if (fullQuestion.open !== ask) return;
  ask.tables = ask.tables.map((x) => {
    // A transform-only run reads the raw table, which is not what the strip read.
    const rows = found?.[x.table] ?? (transformOnly || stamp === null ? null : strip.read(x.table, date, stamp));
    return rows ? { ...x, ...rows, numbers: "known" } : { ...x, numbers: "unknown" };
  });
  redraw();
}

/**
 * The one question before anything which replaces a table, for every way of
 * running: first the leave for code, then (the caller has the date) whether
 * there is something to ask, decided without calculating, and the question.
 * True: go on.
 */
async function mayReplace(transformOnly: boolean, date: string | null, opener: HTMLElement | null, days?: Days): Promise<boolean> {
  const loads = Object.values(state.N).filter((n) => n.t === "load" && n.c[1][1] === "overwrite");
  // What holds a run back is said by the run itself.
  if (!loads.length || state.busy || state.liveRun || notConnected(state, state.baseline).length || Object.values(state.N).some((n) => n.insert)) return true;
  if (page.focusMissing()) return false;
  const abort = new AbortController();
  let graph = graphKey(), stopped = false;
  stopCheck = () => { stopped = true; abort.abort(); };
  redraw();
  try {
    // What the run would say of a file or of code which changed elsewhere comes
    // before any question. Code which is typed here is not written for this.
    if (!(await refresh()) || state.review || stopped) return false;
    const outside = codeFiles.dirty() ? "" : await codeFiles.write(true);
    if (outside) {
      say(outside);
      return false;
    }
    graph = graphKey();
    if (Object.values(state.N).some((n) => n.t === "py" || n.t === "collect")) {
      const probe = await answered({ seq: Date.now(), check: { probe: true }, ask_python: true }, abort.signal).catch(() => null);
      if (probe?.python_ask && !(await askPython(probe.python_ask))) return false;
    }
    const typed = Object.values<any>(serialize()).map((s) => s.code).filter((code) => code && codeFiles.unsaved(code));
    const checked = { transform_only: transformOnly, typed, range: !!days };
    const late = setTimeout(() => abort.abort(), PATIENCE);
    const found = (await answered({ seq: Date.now(), date: date ?? undefined, check: checked }, abort.signal).catch(() => null))?.check ?? null;
    clearTimeout(late);
    if (stopped) return false;
    if (graph !== graphKey()) {
      say(t("stale"));
      return false;
    }
    // What cannot be known is asked about, never passed over.
    const tables: FullTable[] = (found?.tables ?? loads.map((n) => ({ table: n.n, reason: "unknown", others: [] }))).map((x: FullTable) => ({ ...x, numbers: "counting" }));
    if (!tables.length) return true;
    const scheduled = state.lineJob ? await request("schedule_job", { job: state.lineJob }).then((r) => readData<any>(r)).then((d) => !!d.entry, () => false) : false;
    stopCheck = null;
    return await new Promise<boolean>((resolve) => {
      const counting = new AbortController();
      const ask: FullAsk = {
        first: !!found?.first, changes: found?.changes ?? [], tables, scheduled, opener, days,
        answer: (run) => {
          counting.abort();
          fullQuestion.open = null;
          redraw();
          if (run && (graph !== graphKey() || state.liveRun)) {
            say(state.liveRun ? t("jobRunning") : t("stale"));
            resolve(false);
          } else resolve(run);
        },
      };
      fullQuestion.open = ask;
      redraw();
      void count(ask, checked, date, found?.stamp ?? null, transformOnly, counting);
    });
  } catch (error: any) {
    say(error.message || t("actionError"));
    return false;
  } finally {
    stopCheck = null;
    redraw();
  }
}

// Several days replace a table day after day, so they are asked about once, before the first.
rangeGate.may = (first, last) => mayReplace(false, last, null, { count: Math.round((Date.parse(last) - Date.parse(first)) / 86400000) + 1, last });

// A later Resume withdraws a Run or Start over that is still being checked.
let inspecting = false, inspection = 0;
page.checking = () => inspecting || !!stopCheck;

const say = (sentence: string) => {
  state.alert = sentence;
  redraw();
};

/** The check before a run refused it, as for a file which was changed after it
 * was loaded. What the run before said, such as "No new files", is not about
 * this press and gives way to the reason. */
const refused = (sentence: string) => {
  if (!canResume()) state.outcome = null;
  state.msg = "";
  state.notice = t("runNotStarted");
  say(sentence);
};

export async function resumeRun(): Promise<unknown> {
  if (!canResume()) return say(resumeReason(state.outcome?.resume) || t("resumeEdited"));
  inspection++;
  opens.atRun = opens.count;
  const run_id = state.outcome.run_id;
  const run = async (given?: Given): Promise<void> => {
    forget();
    await action("run", { steps: serialize(), resume: true, run_id, ...given });
    await askAgain(given, run, null);
  };
  // A run which stopped to ask about a new table would stop there again.
  if (await askTables(run, document.activeElement as HTMLElement | null)) return;
  return run();
}

/**
 * Resume pressed over a wide code screen: code typed there is written first, and
 * the screen is closed, so that the run and what it refuses are seen.
 */
export async function resumeOverCode() {
  const why = await codeFiles.write(false);
  closeWide();
  if (why) return say(why);
  // Waited for, so that a button knows when its press is over.
  return resumeRun();
}

/** The question a run of a collect step is held for. */
export const tablesQuestion: { open: null | { found: Asked[]; pick: (given: Given) => void; cancel: () => void } } = { open: null };

/** Ask which rows a new table gets, where the job has one. True: the run waits. */
async function askTables(run: (given: Given) => unknown, opener: HTMLElement | null) {
  if (state.busy || state.liveRun || !Object.values(state.N).some((n) => n.t === "collect")) return false;
  const graph = graphKey();
  let found: Asked[] = [];
  try {
    const data = await readData<{ new_tables?: Asked[] }>(await request("python", { job: state.job, op: "positions", doc: { steps: serialize(), run_date: state.runDate } }));
    found = data.new_tables ?? [];
    // Also what only a run can see, such as two steps whose code changed places.
    if (!found.length) {
      const stopped = Object.values<any>(state.N).flatMap((x) => (x.record?.new_tables ? [x.record.new_tables] : []));
      found = [...new Map<string, Asked>(stopped.map((x) => [x.step, x])).values()];
    }
  } catch {
    // The run itself asks the same, and says why it cannot.
  }
  if (graph !== graphKey()) {
    say(t("stale"));
    return true;
  }
  if (!found.length) return false;
  const close = () => {
    tablesQuestion.open = null;
    redraw();
  };
  tablesQuestion.open = {
    found,
    pick: (given) => {
      close();
      if (graph !== graphKey() || state.busy || state.liveRun) return say(state.liveRun ? t("jobRunning") : t("stale"));
      void run(given);
    },
    cancel: () => { close(); opener?.focus(); },
  };
  redraw();
  return true;
}

/** After an answered run: where the job or a table changed since its list was
 * shown, the run stopped again, and the new list is asked about. */
async function askAgain(given: Given | undefined, run: (given: Given) => unknown, opener: HTMLElement | null) {
  if (given) await askTables(run, opener);
}

export async function startRun(transformOnly: boolean, opener: HTMLElement | null, confirmed?: string, changed = false, wired = false, fromStart = false, sameSource = false, given?: Given): Promise<void> {
  if (codeFiles.naming.size) await codeFiles.named();
  if (stopCheck || fullQuestion.open) return;
  // A step opened from here on stays open when the run ends.
  if (confirmed === undefined && !wired) {
    opens.atRun = opens.count;
    proposals.take();
  }
  if (confirmed === undefined && !wired && askUnwired((ok) => startRun(transformOnly, opener, undefined, false, ok, fromStart, sameSource, given), opener)) return;
  // Reading from the start fills every table, so nothing is left to ask.
  if (confirmed === undefined && !transformOnly && !fromStart && !given && (await askTables((pick) => startRun(transformOnly, opener, undefined, false, true, fromStart, sameSource, pick), opener))) return;
  // A later step of the same run already has its date.
  if (confirmed === undefined) {
    runDate.choice = null;
    if (state.runDate && opener?.id === "loadNow") runDate.choice = runDate.preview;
    else if (state.runDate && !state.busy && !state.liveRun && runDate.ask) {
      if (page.focusMissing()) return;
      const graph = graphKey();
      runDate.choice = await runDate.ask(opener);
      if (!runDate.choice) return;
      if (graph !== graphKey()) return say(t("stale"));
    }
    if (!(await mayReplace(transformOnly, runDate.choice, opener))) return;
  }
  const run = async () => {
    // A range which ended is not what the head speaks of any more.
    forget();
    await action("run", { steps: serialize(), transform_only: transformOnly, ...(fromStart && { from_start: true }), ...(sameSource && { same_source: true }), ...given });
    await askAgain(given, (pick) => startRun(transformOnly, opener, undefined, false, true, fromStart, sameSource, pick), opener);
  };
  // Only a table which this run would add to again: one which is still in the
  // job, and not one which is built anew from the start.
  const prior: string[] = ((state.outcome?.loaded_appends || []) as string[]).filter((table) => Object.keys(state.N).some((k) =>
    state.N[k].t === "load" && state.N[k].n === table && !(given?.new_tables === "from-start" && collected(state, k))));
  const graph = graphKey(), reviewedRun = state.outcome?.run_id;
  let repeated: string[] = [], token: string | undefined;
  if (!transformOnly && Object.values(state.N).some((n) => n.t === "load" && n.c[1][1] === "append")) {
    if (page.focusMissing()) return;
    if (inspecting || state.busy || state.liveRun) return say(state.liveRun ? t("jobRunning") : t("actionBusy"));
    inspecting = true;
    const mine = ++inspection;
    try {
      // The click waits for both reads: if one is lost, the sentence stays.
      waitedFor(true);
      const requested = state.revision;
      if (!(await refresh()) || state.revision !== requested || state.review || mine !== inspection) return;
      if (graph !== graphKey()) throw Error(t("stale"));
      const response = await request("append-risk", { job: state.job, revision: state.revision, steps: serialize(), run_date: state.runDate,
        date: runDate.choice ?? undefined, unchanged: state.baseline === graph });
      const data = await readData(response);
      if (mine !== inspection) return;
      if (data.conflict) { await refresh(); return; }
      if (data.error) throw Error(data.error);
      if (graph !== graphKey() || state.revision !== requested || reviewedRun !== state.outcome?.run_id) throw Error(t("stale"));
      token = data.input_revision;
      changed = confirmed !== undefined && token !== confirmed;
      if (confirmed !== undefined && !changed) return void (await run());
      repeated = data.repeated_appends.filter((x: string) => !prior.includes(x)).map((x: string) => `${x} (${data.repeated_files[x].join(", ")})`);
    } catch (error: any) {
      if (mine === inspection) refused(error.message || t("actionError"));
      return;
    } finally {
      waitedFor(false);
      inspecting = false;
    }
  }
  if (!changed && !prior.length && !repeated.length) return void (await run());
  const restoreFocus = () => {
    // Preview has already closed. Its Run button can no longer take focus.
    for (const button of [opener, document.getElementById("resumeRun"), document.getElementById("restartRun")]) {
      const b = button as HTMLButtonElement | null;
      if (b && !b.disabled && b.getClientRects().length) { b.focus(); break; }
    }
  };
  const close = () => {
    confirmation.open = null;
    redraw();
  };
  const then = (fn: () => unknown) => async () => {
    close();
    if (state.outcome?.run_id !== reviewedRun || graphKey() !== graph || state.liveRun) return say(state.liveRun ? t("jobRunning") : t("stale"));
    await fn();
    // A failed request may have temporarily hidden the recovery controls.
    if (document.activeElement === document.body) restoreFocus();
  };
  confirmation.open = {
    button: prior.length ? t("startOver") : t("appendAgain"),
    risk: [uncertainTables(state.outcome), changed ? t("inputChanged") : "",
      prior.length ? fill(t("appendRestart"), { tables: prior.join(", ") }) : "",
      repeated.length ? fill(t("sameContent"), { tables: repeated.join(", ") }) : ""].filter(Boolean).join(" "),
    resume: canResume(),
    cancel: () => { close(); restoreFocus(); },
    start: then(token === undefined ? run : () => startRun(transformOnly, opener, token, false, false, fromStart, sameSource, given)),
    resumeInstead: then(resumeRun),
  };
  redraw();
}
