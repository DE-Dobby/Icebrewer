// What the page "Table care" holds, and what its buttons ask of the server.
// An action runs on the server: the page only asks how far it is, so a lost
// answer, a reload or a second tab changes nothing.
import { readData, send } from "../api/client.ts";
import { lang, t } from "../core/i18n.ts";
import { createStore } from "../core/pageStore.ts";
import { plain, written } from "../ui/BackDialog.tsx";
import type { Detail, Dropped, Filter, Job, Part, Plan, Preview, Row, Rows, Sort, Tree, View } from "./model.ts";

const query = new URLSearchParams(location.search);
export const table = query.get("table");
export const TABS = ["data", "snapshots", "trace", "checks", "care"] as const;
export type Tab = (typeof TABS)[number];
/** An address of the earlier first tab, "overview", opens the data. */
export const tab: Tab = TABS.find(name => name === query.get("tab")) ?? "data";
export const tableHref = (name: string, of: Tab = "data") =>
  "/care?table=" + encodeURIComponent(name) + (of === "data" ? "" : "&tab=" + of);

export const store = createStore({
  rows: null as Row[] | null,
  filter: "all" as "all" | "need",
  /** What the list shows: how the loads went, or what tidying would do. */
  mode: (query.get("view") === "tidy" ? "tidy" : "loads") as "loads" | "tidy",
  detail: null as Detail | null,
  /** The preview shown while an action runs, from before it started. */
  preview: null as Preview | null,
  /** The action this tab has seen, whose end it says. */
  seen: null as string | null,
  lost: false,
  starting: false,
  error: "",
  /** The tables of the left side. */
  tree: null as Tree | null,
  search: "",
  /** What the chosen table holds. */
  view: null as View | null,
  /** A rollback is on its way. */
  rolling: false,
  /** The rows which were asked for: of an older snapshot, filtered or ordered.
   * Null shows the first rows of the present one. */
  shown: null as Rows | null,
  at: query.get("at"),
  sort: null as Sort | null,
  filters: [] as Filter[],
  /** The ID of the read which is under way. */
  reading: null as string | null,
  refused: "",
  /** The rollback which the dialog asks about. */
  plan: null as Plan | null,
  /** What the last try to go back said, in the dialog and on the page. */
  planError: "",
  failed: "",
  /** What the last rollback said. */
  went: [] as string[],
});

const key = "icebrewer.care:" + table;

function remember(id: string | null) {
  store.set({ seen: id });
  try {
    if (id) sessionStorage.setItem(key, id);
    else sessionStorage.removeItem(key);
  } catch {
    /* A tab without storage forgets at a reload, no more. */
  }
}

async function ask<T extends { error?: string }>(action: string, body: unknown = {}) {
  const data = await readData<T>(await send(action, body));
  if (data.error) throw Error(data.error);
  return data;
}

let timer: ReturnType<typeof setTimeout> | undefined;
let asked = 0;

function later(milliseconds: number) {
  clearTimeout(timer);
  timer = setTimeout(load, milliseconds);
}

export async function load() {
  clearTimeout(timer);
  const number = ++asked;
  try {
    if (table === null) {
      const data = await ask<{ tables: Row[]; error?: string }>("care_list");
      if (number !== asked) return;
      store.set({ rows: data.tables, error: "" });
      if (data.tables.some(r => r.status === "running")) later(2000);
    } else {
      const data = await ask<Detail>("care_table", { table });
      // An answer which comes late says nothing about now.
      if (number !== asked) return;
      take(data);
    }
  } catch (e) {
    if (number !== asked) return;
    store.set({ error: (e as Error).message });
    later(2000);
  }
}

function take(data: Detail) {
  const job = data.job ?? null;
  const running = job?.state === "running";
  const { seen } = store.get();
  if (running && seen !== job.id) remember(job.id);
  // The server which ran it is gone, and with it what it would have said.
  const lost = !!seen && !job;
  if (lost || (seen && !running && job?.id !== seen)) remember(null);
  // What an action changed is read again.
  if (!running && store.get().detail?.job?.state === "running") void look();
  store.set({
    detail: data,
    preview: data.preview ?? job?.preview ?? store.get().preview,
    lost: store.get().lost || lost,
    error: "",
  });
  if (running) later(500);
  else if (data.taken) later(2000);
}

let looked = 0;

/** The tables of the left side, and what the chosen one holds. */
export async function look() {
  const number = ++looked;
  try {
    const tree = await ask<Tree>("table_tree");
    if (number !== looked) return;
    store.set({ tree });
    if (table !== null) {
      const view = await ask<View>("table_view", { table, lang: lang() });
      if (number !== looked) return;
      store.set({ view });
      // What was asked for is read again: the present rows may be others now.
      const { at, sort, filters } = store.get();
      if (at || sort || filters.length) void readRows();
    }
  } catch (e) {
    if (number === looked) store.set({ error: (e as Error).message });
  }
}

const id = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");

/** The filters and the order of the rows on the page. One which the server
 * refuses is taken back, so that what is named stands for what is shown. */
let applied: { filters: Filter[]; sort: Sort | null } = { filters: [], sort: null };

/** The rows of the chosen snapshot, filtered and ordered over all of it. */
export async function readRows() {
  const { at, sort, filters, reading } = store.get();
  if (table === null) return;
  if (reading) void send("table_rows_stop", { table, request: reading }).catch(() => {});
  if (!at && !sort && !filters.length) {
    applied = { filters, sort };
    store.set({ shown: null, reading: null, refused: "" });
    return;
  }
  const request = id();
  store.set({ reading: request, refused: "" });
  try {
    const shown = await ask<Rows>("table_rows", { table, snapshot: at, sort, filters, request, lang: lang() });
    if (store.get().reading !== request) return;
    applied = { filters, sort };
    store.set({ shown, reading: null });
  } catch (e) {
    if (store.get().reading === request) store.set({ ...applied, refused: (e as Error).message, reading: null });
  }
}

export function showAt(at: string | null) {
  store.set({ at, shown: null });
  const url = new URL(location.href);
  if (at) url.searchParams.set("at", at);
  else url.searchParams.delete("at");
  history.replaceState(null, "", url);
  void readRows();
}

export function orderBy(column: string) {
  const { sort } = store.get();
  // Smallest first, then largest first, then as stored.
  store.set({ sort: sort?.column !== column ? { column, desc: false } : sort.desc ? null : { column, desc: true } });
  void readRows();
}

export function filterBy(filters: Filter[]) {
  store.set({ filters });
  void readRows();
}

export function stopReading() {
  const { reading } = store.get();
  if (reading) void send("table_rows_stop", { table, request: reading }).catch(() => {});
}

const planOf = (snapshot: string) => ask<Plan>("table_back_plan", { table, snapshot });

/** Ask what going back would do. A table without partners is asked about in
 * one sentence, as before; else the dialog shows all of them. */
export async function askBack(snapshot: string, sentence: string) {
  const { rolling } = store.get();
  if (rolling) return;
  store.set({ rolling: true, failed: "", planError: "", went: [] });
  let plan: Plan | null = null;
  try {
    plan = await planOf(snapshot);
  } catch (e) {
    store.set({ failed: (e as Error).message });
  }
  store.set({ rolling: false });
  if (!plan) return;
  if (plain(plan)) {
    if (confirm(sentence)) await goBack(plan);
  } else store.set({ plan });
}

export const planAgain = () => planOf(store.get().plan!.snapshot);

export function meanwhile(plan: Plan) {
  if (store.get().plan) store.set({ plan, planError: t("tablesMeanwhile") });
}

export function closePlan() {
  store.set({ plan: null, planError: "" });
}

/** The rows which would leave one table. */
export const droppedRows = (one: string, snapshot: string) =>
  ask<Dropped>("table_dropped", { table: one, snapshot });

/** Make the older snapshots the current ones, as the command "rollback" does. */
export async function goBack(plan: Plan) {
  if (store.get().rolling) return;
  const asked = !!store.get().plan;
  store.set({ rolling: true, planError: "", failed: "" });
  try {
    const current = Object.fromEntries(plan.tables.map(x => [x.table, x.current]));
    const done = await ask<{ tables: string[]; paused: string[]; airflow: boolean; error?: string }>("table_rollback", { table, snapshot: plan.snapshot, current, lang: lang() });
    const when = new Date(plan.tables[0].time).toLocaleString(document.documentElement.lang, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    store.set({
      went: [
        t("tablesWent").replace("{time}", when),
        ...done.paused.map(job => t(done.airflow ? "tablesAirflow" : "scheduleRolledBackScreen").replace(done.airflow ? "{jobs}" : "{job}", job)),
      ],
      plan: null,
      at: null,
      shown: null,
    });
  } catch (e) {
    const said = (e as Error).message;
    // The dialog stays with what was said, or comes to say it, and asks again
    // about what is there now. One which was closed stays closed.
    const fresh = await planOf(plan.snapshot).catch(() => null);
    if (asked ? !!store.get().plan : !!fresh)
      store.set({ plan: fresh ?? plan, planError: fresh && written(plan, fresh) ? t("tablesMeanwhile") : said });
    else store.set({ failed: said });
  }
  await look();
  await load();
  store.set({ rolling: false });
}

export function choose(filter: "all" | "need") {
  store.set({ filter });
}

export function chooseMode(mode: "loads" | "tidy") {
  store.set({ mode, filter: "all" });
  const url = new URL(location.href);
  if (mode === "tidy") url.searchParams.set("view", "tidy");
  else url.searchParams.delete("view");
  history.replaceState(null, "", url);
}

/** A run which ends, started here or anywhere, has the page read again,
 * whichever tab is open. */
async function follow() {
  const { view, rolling } = store.get();
  if (document.hidden || rolling || !view?.writer) return;
  try {
    const now = await ask<{ newest: [string, string] | null; snapshot: string | null; error?: string }>("table_state", { table });
    // Compared with what the page holds by then.
    const held = store.get().view;
    if (!held?.writer) return;
    const last = held.writer.last;
    const current = held.snapshot ?? null;
    if ((now.newest && (now.newest[0] !== last?.run_id || now.newest[1] !== last.status)) || now.snapshot !== current) {
      await look();
      await load();
    }
  } catch {
    /* A server which is gone is named by the page already. */
  }
}

export function search(text: string) {
  store.set({ search: text });
}

export async function start(): Promise<void> {
  void look();
  if (table !== null) setInterval(follow, 3000);
  if (table !== null) {
    try {
      store.set({ seen: sessionStorage.getItem(key) });
    } catch {
      /* As above. */
    }
  }
  await load();
}

export async function act(parts: Part[]) {
  const { starting, preview } = store.get();
  if (starting || table === null) return;
  const request = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
  store.set({ starting: true, lost: false, error: "" });
  // Kept before the answer: one which is lost still started the action.
  remember(request);
  // A read which is under way must not take the new action for a lost one.
  asked++;
  clearTimeout(timer);
  try {
    await ask<{ job: Job; error?: string }>("care_start", { table, parts, request, as_of: preview?.as_of });
    await load();
  } catch (e) {
    const said = (e as Error).message;
    const before = store.get().detail;
    await load();
    // Whether it started is told by what the server holds now. A server which
    // says nothing leaves that open, for a later read to answer.
    const after = store.get().detail;
    if (after !== before && after?.job?.id !== request) {
      remember(null);
      store.set({ lost: false, error: said });
    }
  } finally {
    store.set({ starting: false });
  }
}

export async function stop() {
  try {
    await ask("care_stop", { table });
  } catch (e) {
    store.set({ error: (e as Error).message });
  }
}

/** Leave the result of an action and look at the table again. */
export function dismiss() {
  remember(null);
  store.set({ lost: false });
  load();
}

export function serverHeard(sentence: string) {
  if (store.get().error !== sentence) return;
  store.set({ error: "" });
  // What could not be read while it was gone.
  if (table !== null) void look();
  void load();
}
