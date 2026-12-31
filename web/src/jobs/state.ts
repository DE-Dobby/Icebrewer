// What the jobs page holds, how it lists and what its controls do.
import { readData, send } from "../api/client.ts";
import { askPython, type Asked } from "../core/python-ask.ts";
import type {
  AppendRisk, Cut, FilesReply, JobsReply, Line, LineEntry, ListRow,
} from "../api/types.ts";
import { num } from "../core/values.ts";
import { t } from "../core/i18n.ts";
import { createStore } from "../core/pageStore.ts";
import { can, has } from "../core/can.ts";
import { more } from "./more.ts";
import type * as ranges from "../ui/range.ts";
import { groups, holds, models, order, part, section } from "./model.ts";
import type { Filter, Model } from "./model.ts";
import type { List } from "../schedule/api.ts";
import { schedulePart, type Schedule } from "../schedule/part.ts";

export type Empty = "" | "noMatch" | "noJobs";

export const store = createStore({
  /** The newest run of all jobs, where it ended before all had their turn. */
  cut: null as Cut | null,
  /** The job of a run of all jobs which runs now: its Stop ends the whole. */
  nightEntry: null as LineEntry | null,
  /** The text of the search, which both tabs keep. */
  query: "",
  /** The rows on screen, in their order. */
  rows: [] as Model[],
  /** Every registered job, whatever the list shows: null until it is read. */
  known: null as Model[] | null,
  counts: null as Record<Filter, number> | null,
  filter: "all" as Filter,
  unfolded: new Set<string>() as ReadonlySet<string>,
  menuKey: null as string | null,
  /** The rows whose button was pressed and has no answer yet. */
  busy: new Set<string>() as ReadonlySet<string>,
  /** The entries of the line which were cancelled and have not left it yet. */
  leaving: new Set<string>() as ReadonlySet<string>,
  empty: "" as Empty,
  draftSaved: false,
  versionHint: false,
  fileNote: "",
  /** Said where a place is free and the first job still does not fit. */
  room: "",
  error: "",
  draftWarning: "",
  skipped: "",
  createOpen: false,
  filename: "",
  openable: false,
  exampleBusy: false,
  /** More than one job can run, also where the search shows one. */
  several: false,
  /** A run of all jobs which this page asked for is under way. */
  night: false,
  /** The runs of all jobs have started: nothing is said while a question is open. */
  nightGoing: false,
  /** The server says so, also of a run of all jobs which another page began. */
  allGoing: false,
  /** The run which the banner goes on with. */
  resuming: "",
  tab: (globalThis.location?.search.includes("tab=schedule") ? "schedule" : "jobs") as "jobs" | "schedule",
  /** What /schedule_list answered last. */
  plan: null as List | null,
  planError: "",
  schedule: null as Schedule | null,
});

export const id = <T extends HTMLElement = HTMLElement>(name: string) => document.getElementById(name) as T;
const rowOf = (key: string) => document.querySelector<HTMLTableRowElement>(`#items tr[data-id="${CSS.escape(key)}"]`);

export async function project<T extends { error?: string }>(action: string, body: unknown = {}) {
  const data = await readData<T>(await send(action, body));
  if (data.error) throw Error(data.error);
  return data;
}

let latestJobs: ListRow[] | null = null,
  line: Line | null = null,
  fileData: FilesReply | null = null,
  everyFile: FilesReply | null = null,
  fileRequest = 0;
let running = false,
  timer: ReturnType<typeof setTimeout> | undefined,
  poll: AbortController | null | undefined;
// Those of them which start a job, in the order in which they were pressed.
const starting = new Set<string>();
let sent = Promise.resolve();
let draftArchives: string[] = [];
let actionError = "",
  listError = "";
/** Why a job did not start or has failed, by the key of its row. One which runs
 * already is said until that run is over. */
const refused = new Map<string, { text: string; at: number; runs?: "asked" | "seen" }>();
// A press takes away what was said longer ago than this. Several may be refused in a row.
const SAID = 10_000;
// The runs started here whose end is not known yet, and their jobs.
const awaited = new Map<string, Model>();
// The runs whose request got no answer, with their jobs. They may go on all the same.
const unheard = new Map<string, string>();
// The jobs whose Stop was taken, so that their end is said as the answer to it.
const stopped = new Set<string>();
// Why the last listing of the project files failed. It is asked again.
let filesError = "";

/** A First, Cancel or Stop is on its way. */
let moving = false;

export const serverHeard = {
  asked: () => moving || !!store.get().busy.size || store.get().exampleBusy,
  clear: (sentence: string) => {
    if (actionError === sentence) {
      actionError = "";
      showErrors();
    }
  },
};

export async function listFiles() {
  const request = ++fileRequest;
  try {
    const query = id<HTMLInputElement>("jobSearch").value;
    const data = await project<FilesReply>("files", { query });
    if (request !== fileRequest) return;
    // A run has registered a file whose job the list of jobs does not have yet.
    // Its row stays meanwhile, and the keyboard focus on it.
    for (const file of fileData?.files || []) {
      const info = fileData!.fileInfo[file];
      if (data.files.includes(file) || !inLine(info.job) || latestJobs?.some(j => j.id === info.job)) continue;
      data.files.push(file);
      data.fileInfo[file] = info;
    }
    fileData = data;
    if (!query.trim()) everyFile = data;
    if (filesError && actionError === filesError) {
      actionError = "";
      showErrors();
    }
    filesError = "";
  } catch (e) {
    if (request !== fileRequest) return;
    // Files listed before stay listed.
    fileData ||= { files: [], fileInfo: {}, total: 0 };
    actionError = filesError = (e as Error).message;
    showErrors();
  }
  paint();
}

/** Until then the rows stay where they are, so that the next press meets the
 * job it is meant for. It is longer than a double click. */
let still = 0;
const STILL = 600;
function holdStill() {
  still = performance.now() + STILL;
  setTimeout(paint, STILL + 10);
}

/** Whether somebody is about to press a button. The one of another job must not
 * come under the pointer then. A pointer which was left there holds nothing. */
let aimedAt = -Infinity;
const AIM = 2000;
let aimEnd: ReturnType<typeof setTimeout>;
function aiming() {
  const left = aimedAt + AIM - performance.now();
  if (left <= 0 || !document.querySelector("#items tr[data-id] button:hover")) return false;
  clearTimeout(aimEnd);
  aimEnd = setTimeout(paint, left + 10);
  return true;
}

/** A row must not move away from the pointer or the keyboard. */
function heldRow() {
  const hover = matchMedia("(hover: hover)").matches && document.querySelector("#items tr:hover");
  return hover || document.activeElement?.closest("#items tr") || store.get().busy.size || store.get().menuKey;
}

/** The job of a row: one of the line has its own key. */
const jobOf = (m: Model) => (m.kind === "line" ? m.entry?.job : m.id);

/** The control of a row which has the focus, so that it can have it again
 * after the row has been drawn anew. */
function focusedControl() {
  const active = document.activeElement as HTMLElement | null;
  const row = active?.closest<HTMLElement>("#items tr[data-id]");
  if (!active || !row) return null;
  return {
    active,
    key: row.dataset.id!,
    job: store.get().rows.filter(m => m.key === row.dataset.id).map(jobOf)[0],
    cell: active.closest<HTMLTableCellElement>("td,th")!.cellIndex,
    name: active.dataset.f,
    action: active.matches(".actions > .primary, .actions > .run"),
  };
}

/** The row of what had the focus. While a job starts or ends, its row can be
 * that of the job or that of its run in the line, each with its own key. */
function rowNow({ key, job }: { key: string; job?: string | null }) {
  const other = () => store.get().rows.find(m => jobOf(m) === job);
  return rowOf(key) || (job ? rowOf(other()?.key ?? "") : null);
}

/** What has the focus in place of the button which started the job. */
let lent: Element | null = null;
/** The focus of a row which no list had just now. It gets it back with the row,
 * unless the person has meanwhile pressed something. */
let missed: ReturnType<typeof focusedControl> = null;
for (const type of ["pointerdown", "keydown"])
  globalThis.addEventListener?.(type, () => (missed = null), true);
function refocus(before: ReturnType<typeof focusedControl>) {
  // Safari keeps the focus on a button just hidden until later, then drops it.
  if (!before || (document.activeElement === before.active && !before.active.hidden)) return;
  const cell = (rowNow(before)?.children[before.cell] ?? null) as HTMLElement | null;
  missed = cell ? null : before;
  if (!cell) return;
  const started = before.action && !before.name || before.active === lent;
  const target = started
    ? cell.querySelector<HTMLElement>(":scope > a:not([hidden]), :scope > .run:not([hidden])")
    : before.name
      ? cell.querySelector<HTMLElement>(`[data-f="${CSS.escape(before.name)}"]`)
      : null;
  const back = target ?? cell.querySelector<HTMLElement>(":scope > .more");
  if (started) lent = back;
  back?.focus({ preventScroll: true });
}

export function paint(force = false) {
  // Wait for both lists so rows never push each other down on load.
  if (!latestJobs || !fileData) return;
  const facts = { cut: store.get().cut, plan: store.get().plan };
  const all = models(latestJobs, fileData, line, starting, facts);
  // The search narrows the rows, not the counts on the filters. The server
  // searches the files, so count the last list it sent without a search.
  const listing = everyFile || fileData,
    whole = listing === fileData ? all : models(latestJobs, listing, line, starting, facts);
  const count = { all: whole.length + Math.max(0, listing.total - listing.files.length) } as Record<Filter, number>;
  for (const name of Object.keys(groups) as (keyof typeof groups)[]) count[name] = whole.filter(groups[name]).length;
  if (force) still = 0;
  const waits = performance.now() < still || (!force && aiming());
  let { filter, menuKey } = store.get();
  if (filter !== "all" && !count[filter] && !waits && !heldRow()) filter = "all";
  const query = id<HTMLInputElement>("jobSearch").value.trim().toLowerCase();
  const matches = (m: Model) => (filter === "all" || groups[filter](m)) && holds(m, query);
  const visible = all.filter(matches).sort(order);
  const byKey = new Map(all.map(m => [m.key, m]));
  let keys = visible.map(m => m.key);
  if (waits) {
    const before = store.get().rows;
    // An entry of the line which was cancelled is gone at once.
    for (const m of before) if (m.kind === "line" && !byKey.has(m.key)) byKey.set(m.key, m);
    const current = before.filter(m => byKey.has(m.key));
    for (const m of current) byKey.get(m.key)!.part = part(m);
    const shown = new Set(current.map(m => m.key));
    for (const key of keys) if (!shown.has(key)) byKey.get(key)!.part = "rest";
    keys = [...shown, ...keys.filter(key => !shown.has(key))];
  } else if (!force && heldRow()) {
    const current = [...id("items").children]
      .map(row => (row as HTMLElement).dataset.id!)
      .filter(key => byKey.has(key));
    // Among those which run, wait or do neither. A job which starts goes to its part.
    keys = [...current, ...keys.filter(key => !current.includes(key))];
    const place = (key: string) => section(byKey.get(key)!);
    const waiting = keys.filter(key => place(key) === "waiting").sort((a, b) => order(byKey.get(a)!, byKey.get(b)!));
    keys = [...keys.filter(key => place(key) === "running"), ...waiting, ...keys.filter(key => place(key) === "rest")];
  }
  if (menuKey && !keys.includes(menuKey)) menuKey = null;
  const more = fileData.total > fileData.files.length;
  const focused = focusedControl() ?? (document.activeElement === document.body ? missed : null);
  store.set({
    rows: keys.map(key => byKey.get(key)!),
    known: all.filter(m => m.kind === "job"),
    query,
    nightEntry: [...(line?.running ?? []), ...(line?.waiting ?? [])].find(e => e.night) ?? null,
    counts: count,
    filter,
    menuKey,
    empty: keys.length ? "" : all.length || query ? "noMatch" : "noJobs",
    room: waits ? store.get().room : line?.room || "",
    draftSaved: all.some(m => (m.kind === "job" || m.kind === "file") && m.draft),
    several: whole.filter(m => m.kind === "job").length > 1,
    fileNote: more
      ? t("projectFiles") +
        " · " +
        t("fileCount", { shown: num(fileData.files.length), total: num(fileData.total) })
      : "",
  });
  refocus(focused);
  if (tipFor && !tipFor.isConnected) hideTip();
}

const inLine = (job: string) => [...(line?.running || []), ...(line?.waiting || [])].some(e => e.job === job);
const active = (j: ListRow) => !j.draft_only && (j.last?.status === "running" || inLine(j.id));

function render(jobs: ListRow[]) {
  // Drafts are work of an editor.
  if (!can("draft_get"))
    jobs = jobs.filter(j => !j.draft_only).map(j => (j.draft_only || !j.draft ? j : { ...j, draft: undefined }));
  latestJobs = jobs;
  for (const [run, job] of unheard)
    if (inLine(job) || jobs.some(j => !j.draft_only && j.history?.some(h => h.run_id === run))) heardOf(run);
  store.set({ versionHint: jobs.some(j => !j.draft_only && j.changed) });
  running = jobs.some(active) || !!line?.running.length || !!line?.waiting.length;
  // Where only the jobs after it still run, nothing else says why it did not start.
  for (const [key, said] of refused) {
    if (!said.runs) continue;
    if (jobs.some(j => j.id === key && active(j))) said.runs = "seen";
    else if (said.runs === "seen") refused.delete(key);
  }
  paint();
}

function showErrors() {
  // A stopped server fails the list and the action in the same words.
  const message = [...new Set([actionError, ...[...refused.values()].map(said => said.text), listError])].filter(Boolean).join("\n");
  store.set({ error: message });
}

function forget(pressed?: string) {
  actionError = "";
  for (const [key, said] of refused)
    if (key === pressed || performance.now() - said.at > SAID) refused.delete(key);
}

function refuse(m: Model, message: string, runs?: "asked") {
  refused.set(m.key, { text: m.name + " · " + message, at: performance.now(), runs });
}

interface Request {
  op: string;
  job?: unknown;
  /** A file which is not registered, with what was registered as it was shown. */
  file?: { filename: string; applied?: string };
  signal?: AbortSignal;
  revision?: string;
  date?: string | null;
  run_id?: string;
}

/** The server has the run after all, though its answer was lost. */
function heardOf(run: string) {
  if (unheard.delete(run) && !unheard.size && actionError === t("serverDown")) actionError = "";
}

/** What a reply says about the line and about the runs started here. */
function heard(data: Pick<JobsReply, "line" | "ended" | "all_going">) {
  if (data.all_going !== undefined && data.all_going !== store.get().allGoing) store.set({ allGoing: data.all_going });
  if (data.line) {
    line = data.line;
    const waiting = new Set(line.waiting.map(e => e.id));
    const leaving = [...store.get().leaving].filter(key => waiting.has(key));
    if (leaving.length < store.get().leaving.size) store.set({ leaving: new Set(leaving) });
  }
  for (const [run, end] of Object.entries(data.ended || {})) {
    const m = awaited.get(run);
    if (!m) continue;
    awaited.delete(run);
    heardOf(run);
    // It may have been a file, which is a job now or has failed.
    void listFiles();
    if (end.error) refuse(m, end.error);
    const asked = stopped.delete(m.id);
    const answer = end.cancelled || (asked && end.unloaded) ? t(asked ? "lineStoppedEarly" : "lineCancelled")
      : asked && !end.error ? t("lineFinished") : "";
    const said = answer ? m.name + " · " + answer : (end.skip_notes || []).join(" ");
    if (said) store.set({ skipped: said });
  }
}

/** Asks for something which runs code. Where Python is off the person is asked
 * first, and null says that they left it off. */
async function asking<T extends { error?: string }>(action: string, body: object = {}) {
  const data = await project<T & { python_ask?: Asked }>(action, { ...body, ask_python: true });
  if (!data.python_ask) return data as T;
  return (await askPython(data.python_ask)) ? project<T>(action, body) : null;
}

async function request<T = JobsReply>({ op, job, file, signal, revision, date, run_id, asked }: Request & { asked?: boolean }): Promise<T> {
  const response = await send(
    op,
    {
      ...(file || { job }),
      revision,
      registered: op === "append-risk",
      date,
      ...(run_id ? { run_id, detach: true } : {}),
      ...(op === "start" && !asked ? { ask_python: true } : {}),
      ...(op === "list" && awaited.size ? { runs: [...awaited.keys()] } : {}),
    },
    signal,
  );
  const data = await readData<JobsReply & { python_ask?: Asked }>(response);
  if (data.error) throw Error(data.error);
  if (data.python_ask)
    return (await askPython(data.python_ask)) ? request<T>({ op, job, file, revision, date, run_id, asked: true }) : (undefined as T);
  if (signal?.aborted) return data.jobs as T;
  heard(data);
  if (data.cut !== undefined) store.set({ cut: data.cut });
  if (data.draft_ignored) {
    if (data.draft_aside?.length) draftArchives = data.draft_aside.map(path => t("draftAside") + " " + path);
    const message = [...draftArchives, data.draft_ignored.length ? t("draftIgnored") : ""].join(" ").trim();
    store.set({ draftWarning: message });
  }
  return (op === "append-risk" ? data : data.jobs) as T;
}

export function schedule(delay: number) {
  clearTimeout(timer);
  poll?.abort();
  if (!document.hidden) timer = setTimeout(refresh, delay);
}

let planSeen = "";
export async function readPlan(next?: List) {
  try {
    const plan = next ?? (await project<List & { error?: string }>("schedule_list"));
    // Nothing is drawn anew where only the time of the answer changed.
    const seen = JSON.stringify({ ...plan, now: "", entries: plan.entries.map((e) => ({ ...e, next_times: [] })) });
    const changed = seen !== planSeen;
    if (changed) store.set({ plan });
    planSeen = seen;
    if (changed) paint();
    store.set({ planError: "" });
  } catch (e) {
    store.set({ planError: (e as Error).message });
  }
}

export function showTab(tab: "jobs" | "schedule") {
  history.replaceState(null, "", tab === "jobs" ? location.pathname : "?tab=schedule");
  store.set({ tab, menuKey: null });
  void readPlan();
}

export const runJob = (job: string) => {
  const m = store.get().known?.find((row) => row.id === job);
  if (m) void act("start", m);
};
export const stopJob = (job: string) => {
  const entry = line?.running.find((e) => e.job === job);
  if (entry) void move("stop", entry.id);
};

/** The runs in the line of jobs which only have a file here, as last seen. */
let unregistered = "";

async function refresh() {
  const controller = (poll = new AbortController());
  try {
    const jobs = await request<ListRow[]>({ op: "list", signal: controller.signal });
    if (controller.signal.aborted) return;
    // A file run outside the editor has its own progress to follow.
    const known = new Set(jobs.map(j => j.id));
    const runs = (line?.running || []).filter(e => e.job && !known.has(e.job)).map(e => e.id).join();
    if (filesError || runs !== unregistered || (fileData && Object.values(fileData.fileInfo).some(f => f.last?.status === "running" || inLine(f.job))))
      listFiles();
    unregistered = runs;
    render(jobs);
    void readPlan();
    listError = "";
  } catch (e) {
    if (controller.signal.aborted) return;
    listError = (e as Error).message;
  }
  showErrors();
  poll = null;
  // A run of all jobs takes seconds to reach its first row, and may be short.
  schedule(store.get().busy.size || running || store.get().night ? 1000 : 4000);
}

/** Go on with what the run of all jobs which was cut has not done. */
export async function resumeCut() {
  const { cut, night, allGoing } = store.get();
  if (!cut || night || allGoing) return;
  forget();
  showErrors();
  store.set({ night: true, skipped: "" });
  schedule(0);
  await (await actions())?.runAll(hands, cut.run_id);
  store.set({ night: false, nightGoing: false });
  showErrors();
  schedule(0);
}

export const stopAll = () => {
  const entry = store.get().nightEntry;
  if (entry) void move("stop", entry.id);
};

/** A schedule which stopped by itself runs at its times again. */
export async function restartSchedule(job: string) {
  forget(job);
  showErrors();
  try {
    await project("schedule_resume", { job });
  } catch (e) {
    actionError = (e as Error).message;
    showErrors();
  }
  await readPlan();
  schedule(0);
}

/** For the schedule panel, which reads the job as soon as this answers: the
 * press on the list answers before the job is kept. */
export const register = async (key: string) => {
  const m = store.get().rows.find(row => row.key === key) ?? allFiles().find(row => row.key === key);
  if (!m?.info) return;
  try {
    await project("register", { filename: m.file, applied: m.info.applied, revision: m.info.revision });
  } catch (e) {
    refuse(m, (e as Error).message);
    paint();
    return;
  }
  void listFiles();
  schedule(0);
};
const allFiles = () => (latestJobs && fileData ? models(latestJobs, fileData, line) : []);

async function act(op: string, m: Model) {
  if (store.get().busy.has(m.key) || (op === "delete" && !confirm(t("confirm")))) return;
  if (op === "range") {
    try {
      return await (await more()).lookRange(m.id, m.name, true);
    } catch (e) {
      actionError = (e as Error).message;
      return showErrors();
    }
  }
  // Disabling the pressed button drops the keyboard focus, so note it first.
  const from = document.activeElement?.matches(".actions :focus-visible")
    ? (document.activeElement as HTMLElement)
    : null;
  // A job with a run date says which day it is about to run.
  const rule = m.job?.run_date ?? m.info?.run_date;
  let date: string | null | undefined, several: ranges.Chosen | null = null;
  // Starting over offers the failed run's date first.
  const again = op === "restart" ? m.last?.run_date : undefined;
  if (op === "restart") op = m.kind === "file" ? "run-file" : "start";
  if (rule && (op === "start" || op === "run-file")) {
    let chosen: ranges.Chosen | string | null | undefined;
    try {
      chosen = await (await more()).askDate(m, rule, again);
    } catch (e) {
      // The dialog is a part of its own, which may not have come.
      actionError = (e as Error).message;
      return showErrors();
    }
    if (!chosen || store.get().busy.has(m.key)) return;
    if (typeof chosen === "string") date = chosen;
    else several = chosen;
  }
  const { info, id: job } = m;
  const file = op === "register" || op === "run-file" ? { filename: m.file, applied: info!.applied } : undefined;
  const revision = file ? info!.revision : m.revision;
  if (op === "run-file") op = "start";
  // Several may be pressed one after the other: they start in that order.
  const before = sent;
  let answered = () => {};
  sent = new Promise(resolve => (answered = resolve));
  forget(m.key);
  for (const run of unheard.keys()) awaited.delete(run);
  unheard.clear();
  showErrors();
  store.set({ busy: new Set(store.get().busy).add(m.key) });
  if (op !== "delete") store.set({ skipped: "" });
  if (op === "start") {
    starting.add(m.key);
    addEventListener("beforeunload", askToStay);
  }
  holdStill();
  paint();
  schedule(100);
  try {
    if (several) {
      // A range is of a registered job.
      const id = file
        ? (await project<{ job: string; error?: string }>("register", { ...file, revision })).job
        : job;
      await (await more()).startRange(id, m.name, several);
      if (file) void listFiles();
      actionError = listError = "";
      return;
    }
    if (op === "start") {
      const ask = () => request<AppendRisk>({ op: "append-risk", job, file, revision, date });
      const risk = await ask();
      // The question before such a run is the editor's: it is asked there.
      if (risk.replaces?.length && m.href && has("jobs.edit")) return void location.assign(m.href + "&ask=run");
      let seen: AppendRisk | null = risk;
      if (!(await (await more()).repeatsAgreed(async () => { const found = seen ?? (await ask()); seen = null; return found; }))) return;
    }
    await before;
    const run_id = op === "delete" ? undefined : crypto.randomUUID().replaceAll("-", "");
    if (run_id) awaited.set(run_id, m);
    stopped.delete(m.id);
    let jobs;
    try {
      jobs = await request<ListRow[]>({ op, job, file, revision, date, run_id });
    } catch (e) {
      if (run_id && e instanceof TypeError) unheard.set(run_id, job);
      else if (run_id) awaited.delete(run_id);
      throw e;
    }
    schedule(0);
    // Python was left off: nothing was started.
    if (!jobs) {
      awaited.delete(run_id!);
      return;
    }
    render(jobs);
    if (op === "delete") listFiles();
    listError = "";
  } catch (e) {
    const { message } = e as Error;
    // A server which does not answer is not about this job.
    if (e instanceof TypeError) actionError = message;
    else refuse(m, message, op === "start" && message === t("jobRunning") ? "asked" : undefined);
  } finally {
    answered();
    // The reply already says where the job is.
    starting.delete(m.key);
    if (!starting.size) removeEventListener("beforeunload", askToStay);
    const busy = new Set(store.get().busy);
    busy.delete(m.key);
    store.set({ busy });
    paint();
    schedule(0);
    showErrors();
    if (from && document.activeElement === document.body) {
      const cell = rowOf(m.key)?.querySelector(".actions");
      const back = [from, ...(cell?.querySelectorAll<HTMLElement>(".primary, .run, .more") || [])].find(
        e => e.isConnected && !e.hidden && !(e as HTMLButtonElement).disabled,
      );
      lent = back ?? null;
      back?.focus({ preventScroll: true });
    }
  }
}

/** What of this page the actions in jobs-more may change (actions.ts). */
const hands = {
  store, id, project, asking, schedule, refuse,
  fail: (message: string) => {
    actionError = message;
  },
};
export type Hands = typeof hands;

/** Fetches the actions, and says so where they have not come. */
async function actions() {
  try {
    return await more();
  } catch (e) {
    hands.fail((e as Error).message);
  }
}

export async function runAll() {
  if (store.get().night || store.get().allGoing || !confirm(t("runAllConfirm"))) return;
  forget();
  showErrors();
  store.set({ night: true, skipped: "" });
  schedule(0);
  await (await actions())?.runAll(hands);
  store.set({ night: false, nightGoing: false });
  showErrors();
  schedule(0);
}

export async function resume(m: Model) {
  if (store.get().resuming) return;
  forget(m.key);
  showErrors();
  store.set({ resuming: m.last!.run_id });
  await (await actions())?.resume(hands, m);
  store.set({ resuming: "" });
  showErrors();
  schedule(0);
}

/** "first", "cancel" or "stop" of an entry of the line. */
async function move(op: string, key: string) {
  moving = true;
  holdStill();
  const leave = (on: boolean) => {
    const leaving = new Set(store.get().leaving);
    if (on) leaving.add(key);
    else leaving.delete(key);
    store.set({ leaving });
  };
  const pressed = document.activeElement as HTMLElement | null;
  const of = [...(line?.running || []), ...(line?.waiting || [])].find(e => e.id === key);
  if (op === "cancel") {
    // A button which is off cannot keep the keyboard focus.
    const more = pressed?.matches("#items [data-line]:focus-visible")
      ? pressed.closest("td")!.querySelector<HTMLElement>(".more:not(.none)")
      : null;
    leave(true);
    if (more) {
      lent = more;
      more.focus({ preventScroll: true });
    }
  }
  try {
    heard(await project<JobsReply>("line", { op, id: key }));
    if (op === "stop" && of?.job) stopped.add(of.job);
    forget();
  } catch (e) {
    actionError = (e as Error).message;
    if (op === "cancel") {
      leave(false);
      if (lent && document.activeElement === lent) pressed?.focus({ preventScroll: true });
    }
  }
  moving = false;
  if (latestJobs) render(latestJobs);
  showErrors();
  schedule(0);
}

export function closeActions(restore = false) {
  const { menuKey } = store.get();
  if (!menuKey) return;
  const row = rowOf(menuKey);
  store.set({ menuKey: null });
  if (restore) row?.querySelector<HTMLElement>(".more")?.focus();
}

/** A click on one of the buttons of the rows. */
export function press(button: HTMLButtonElement) {
  if (button.disabled) return;
  const row = button.closest("tr")!;
  const m = store.get().rows.find(model => model.key === row.dataset.id);
  if (button.classList.contains("more")) {
    const open = store.get().menuKey !== m!.key;
    closeActions();
    if (open) {
      store.set({ menuKey: m!.key });
      (button.nextElementSibling!.firstElementChild as HTMLElement | null)?.focus();
    }
    return;
  }
  if (button.classList.contains("fold")) {
    const unfolded = new Set(store.get().unfolded);
    if (!unfolded.delete(m!.key)) unfolded.add(m!.key);
    const cell = button.closest("td")!;
    store.set({ unfolded });
    cell.querySelector<HTMLElement>(".fold")!.focus();
    return;
  }
  closeActions(true);
  if (button.dataset.line) return void move(button.dataset.line, m!.entry!.id);
  if (button.dataset.op === "resume") return void resume(m!);
  if (button.dataset.op === "schedule-resume") return void restartSchedule(m!.id);
  if (button.dataset.op) act(button.dataset.op, m!);
}

/** Arrow keys walk the run history, which is one stop in the tab order. */
export function walkHistory(e: { target: EventTarget; key: string; preventDefault: () => void }) {
  const mark = (e.target as Element).closest<HTMLElement>(".history a");
  if (!mark || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  const marks = [...mark.parentElement!.querySelectorAll("a")];
  const at = marks.indexOf(mark as HTMLAnchorElement);
  const next =
    marks[
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? marks.length - 1
          : Math.max(0, Math.min(marks.length - 1, at + (e.key === "ArrowLeft" ? -1 : 1)))
    ];
  next.focus();
}

let tipFor: HTMLElement | null = null;
function hideTip() {
  tipFor?.removeAttribute("aria-describedby");
  tipFor = null;
  id("tip").hidden = true;
}
function showTip(e: Event) {
  const el = (e.target as Element).closest?.<HTMLElement>("[data-tip]");
  if (!el) return;
  // A clipped progress line needs its full text; a short one does not.
  if (el.classList.contains("line") && el.scrollWidth <= el.clientWidth) return;
  hideTip();
  tipFor = el;
  const tip = id("tip");
  tip.textContent = el.dataset.tip!;
  tip.hidden = false;
  // The accessible name of a history mark already says the same words.
  if (el.tagName !== "A") el.setAttribute("aria-describedby", "tip");
  const box = el.getBoundingClientRect(),
    size = tip.getBoundingClientRect();
  tip.style.left = Math.max(4, Math.min(innerWidth - size.width - 4, box.left + box.width / 2 - size.width / 2)) + "px";
  tip.style.top = (box.top - size.height - 6 < 4 ? box.bottom + 6 : box.top - size.height - 6) + "px";
}

export function choose(filter: Filter) {
  store.set({ filter });
  paint(true);
}

export function search() {
  store.set({ query: id<HTMLInputElement>("jobSearch").value.trim().toLowerCase() });
  paint(true);
  listFiles();
}

export function toggleCreate() {
  const createOpen = !store.get().createOpen;
  store.set({ createOpen });
  // Fetched ahead, so that typing does not wait for it.
  if (createOpen) void more(true).catch(() => {});
  id(createOpen ? "jobName" : "newJob").focus();
}

export async function suggest(typed: string) {
  await (await actions())?.suggest(hands, typed);
  showErrors();
}

/** Without the part nothing was suggested, so there is nothing to wait for. */
export function openWhenSuggested() {
  // By the same way as suggest, so that the name typed last is asked about first.
  void actions().then(found => found?.openWhenSuggested(hands));
}

export function openNewJob() {
  if (store.get().openable) location.href = "/?file=" + encodeURIComponent(store.get().filename) + "&new";
}

export async function startExample(button: HTMLButtonElement) {
  store.set({ exampleBusy: true });
  actionError = "";
  showErrors();
  try {
    await (await more()).makeExample(hands);
  } catch (e) {
    actionError = (e as Error).message;
    showErrors();
    store.set({ exampleBusy: false });
    // Disabling it dropped the keyboard focus.
    if (document.activeElement === document.body) button.focus({ preventScroll: true });
  }
}

/** Reloading, going back or closing the tab cannot wait as a link does. */
function askToStay(e: BeforeUnloadEvent) {
  e.preventDefault();
  e.returnValue = true;
}

/** A run which was pressed is lost where the page is left before the server has it. */
let headed = "";
async function leave(e: MouseEvent) {
  const link = (e.target as Element).closest<HTMLAnchorElement>("a[href]");
  if (!link || !starting.size || link.target || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  const waits = !!headed;
  headed = link.href;
  if (waits) return;
  const from = performance.now();
  while (starting.size) await new Promise(next => setTimeout(next, 30));
  const to = headed;
  headed = "";
  // Why it did not start is said here.
  if (!actionError && ![...refused.values()].some(said => said.at >= from)) location.href = to;
}

/** The heading stands close only where its line is full (jobs.css): it is
    measured with its usual gaps first, whatever it says and however wide it is. */
function closeUpWhenFull(heading: HTMLElement) {
  const fit = () => {
    heading.removeAttribute("data-tight");
    // Higher than one line of it can be.
    heading.toggleAttribute("data-tight", heading.offsetHeight > 80);
    // Linux draws the same words some percent wider.
    if (heading.offsetHeight > 80) heading.dataset.tight = "more";
  };
  new ResizeObserver(fit).observe(heading);
  addEventListener("resize", fit);
  new MutationObserver(fit).observe(heading, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
  void document.fonts?.ready.then(fit);
  fit();
}

/** What the page listens to and asks for once it is on screen. */
export function start() {
  const release = () => setTimeout(paint, 0);
  let spot = "";
  document.addEventListener("pointermove", e => {
    // Browsers also send one where only the page moved.
    if (spot !== (spot = e.clientX + "," + e.clientY)) aimedAt = performance.now();
  });
  document.addEventListener("click", e => {
    aimedAt = -Infinity;
    void leave(e);
    if (!(e.target as Element).closest(".actions")) closeActions();
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    hideTip();
    closeActions(true);
  });
  document.addEventListener("focusin", e => {
    const { menuKey } = store.get();
    if (menuKey && (e.target as Element).closest("tr")?.dataset.id !== menuKey) closeActions();
  });
  const items = id("items");
  items.addEventListener("pointerout", e => {
    const row = (e.target as Element).closest("tr");
    if (row && !row.contains(e.relatedTarget as Node)) release();
  });
  items.addEventListener("focusout", release);
  for (const type of ["pointerover", "focusin"]) document.addEventListener(type, showTip);
  for (const type of ["pointerout", "focusout"])
    document.addEventListener(type, e => {
      if ((e.target as Element).closest?.("[data-tip]") === tipFor) hideTip();
    });
  addEventListener("scroll", hideTip, true);
  // The column headings stick under the title bar, whatever its height.
  new ResizeObserver(([entry]) =>
    id("jobs").style.setProperty("--bar", (entry.target as HTMLElement).offsetHeight + "px"),
  ).observe(document.querySelector(".heading")!);
  closeUpWhenFull(document.querySelector<HTMLElement>(".heading")!);
  window.addEventListener("pageshow", e => {
    if (e.persisted) listFiles();
  });
  document.addEventListener("visibilitychange", () => schedule(0));
  listFiles();
  schedule(0);
  schedulePart.load().then((part) => store.set({ schedule: part }), () => {});
}
