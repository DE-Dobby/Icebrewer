// Starting and resuming a run, with the question before rows are appended again.
// A port of startRun and resumeRun of studio.html and the run part of run-date.html.
import { fill, t } from "./i18n.ts";
import { readData, request } from "./server.ts";
import { closeWide, codeFiles } from "./code-files.ts";
import { forget } from "../ui/range.ts";
import { canResume, resumeReason, uncertainTables } from "./outcome.ts";
import { action, page, refresh, waitedFor } from "./session.ts";
import { leadsTo, placesFor, reach, unwired } from "./graph.ts";
import { wire } from "./insert.ts";
import { graphKey, opens, redraw, serialize, state } from "./store.ts";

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
  if (!ends.length || state.busy || state.liveRun || Object.values(N).some((n) => n.insert)) return false;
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

// A later Resume withdraws a Run or Start over that is still being checked.
let inspecting = false, inspection = 0;
page.checking = () => inspecting;

const say = (sentence: string) => {
  state.alert = sentence;
  redraw();
};

export function resumeRun() {
  if (!canResume()) return say(resumeReason(state.outcome?.resume) || t("resumeEdited"));
  inspection++;
  opens.atRun = opens.count;
  forget();
  return action("run", { steps: serialize(), resume: true, run_id: state.outcome.run_id });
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

export async function startRun(transformOnly: boolean, opener: HTMLElement | null, confirmed?: string, changed = false, wired = false, fromStart = false): Promise<void> {
  // A step opened from here on stays open when the run ends.
  if (confirmed === undefined && !wired) opens.atRun = opens.count;
  if (confirmed === undefined && !wired && askUnwired((ok) => startRun(transformOnly, opener, undefined, false, ok, fromStart), opener)) return;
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
  }
  const run = () => {
    // A range which ended is not what the head speaks of any more.
    forget();
    return action("run", { steps: serialize(), transform_only: transformOnly, ...(fromStart && { from_start: true }) });
  };
  const prior: string[] = state.outcome?.loaded_appends || [];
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
      if (mine === inspection) say(error.message || t("actionError"));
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
    start: then(token === undefined ? run : () => startRun(transformOnly, opener, token, false, false, fromStart)),
    resumeInstead: then(resumeRun),
  };
  redraw();
}
