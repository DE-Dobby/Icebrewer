// What the page "Table care" holds, and what its buttons ask of the server.
// An action runs on the server: the page only asks how far it is, so a lost
// answer, a reload or a second tab changes nothing.
import { readData, send } from "../api/client.ts";
import { createStore } from "../core/pageStore.ts";
import type { Detail, Job, Part, Preview, Row, Tree, View } from "./model.ts";

const query = new URLSearchParams(location.search);
export const table = query.get("table");
export const TABS = ["overview", "data", "snapshots", "trace", "checks", "care"] as const;
export type Tab = (typeof TABS)[number];
export const tab: Tab = TABS.find(name => name === query.get("tab")) ?? "overview";
export const tableHref = (name: string, of: Tab = "overview") =>
  "/care?table=" + encodeURIComponent(name) + (of === "overview" ? "" : "&tab=" + of);

export const store = createStore({
  rows: null as Row[] | null,
  filter: "all" as "all" | "need",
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
      const view = await ask<View>("table_view", { table });
      if (number === looked) store.set({ view });
    }
  } catch (e) {
    if (number === looked) store.set({ error: (e as Error).message });
  }
}

/** Make an older snapshot the current one, as the command "rollback" does. */
export async function rollback(snapshot: string) {
  const { rolling, view } = store.get();
  if (rolling) return;
  store.set({ rolling: true, error: "" });
  try {
    await ask("table_rollback", { table, snapshot, current: view?.snapshots?.find(s => s.current)?.id });
  } catch (e) {
    store.set({ error: (e as Error).message });
  }
  await look();
  await load();
  store.set({ rolling: false });
}

export function search(text: string) {
  store.set({ search: text });
}

export async function start(): Promise<void> {
  void look();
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

export function choose(filter: "all" | "need") {
  store.set({ filter });
}

export function serverHeard(sentence: string) {
  if (store.get().error !== sentence) return;
  store.set({ error: "" });
  // What could not be read while it was gone.
  if (table !== null) void look();
  void load();
}
