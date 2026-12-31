// What the run history page holds, and what it asks of the server.
import { askPython, type Asked } from "../core/python-ask.ts";
import { readData, send } from "../api/client.ts";
import { createStore } from "../core/pageStore.ts";
import { t } from "../core/i18n.ts";
import { dayKey, dayOf, weekOf, type Week } from "./model.ts";
import type { Detail } from "./Run.tsx";

const query = () => new URLSearchParams(location.search);

/** "?job=…&run=…" is one run; without "run", the days of one job or of all. */
export const address = () => {
  const q = query();
  return { job: q.get("job"), run: q.get("run"), day: q.get("day") };
};

export const store = createStore({
  week: null as Week | null,
  run: null as Detail | null,
  only: null as "attention" | "success" | null,
  limit: 200,
  /** A resume was pressed and has no answer yet. */
  busy: false,
  /** A Stop is on its way, or has been taken and the run not yet ended. */
  stopping: false,
  error: "",
  /** What the server said no to. It stays while the run is read again. */
  refusal: "",
  today: new Date(),
  /** Which day, job and filter the week was read for. */
  shown: "",
});

let asked = 0;
let timer: ReturnType<typeof setTimeout> | undefined;

async function ask<T extends { error?: string }>(action: string, body: unknown) {
  const data = await readData<T>(await send(action, body));
  if (data.error) throw Error(data.error);
  return data;
}

function later(milliseconds: number) {
  clearTimeout(timer);
  if (!document.hidden) timer = setTimeout(load, milliseconds);
}

/** The day shown: the one of the address, else today. */
export function chosen(today = store.get().today) {
  return dayOf(address().day) ?? today;
}

export async function load() {
  clearTimeout(timer);
  const number = ++asked;
  const { job, run } = address();
  const key = [dayKey(chosen(new Date())), job, store.get().only].join();
  try {
    if (run && job) {
      const detail = await ask<Detail>("history_run", { job, run_id: run });
      if (number !== asked) return;
      store.set({ run: detail, error: "", stopping: store.get().stopping && (!!detail.stop || !!detail.retry) });
      later(detail.going || detail.status === "running" ? 1500 : 15000);
      return;
    }
    const today = new Date();
    const { edges, at } = weekOf(chosen(today), today);
    const { only, limit } = store.get();
    const week = await ask<Week>("history_week", { edges, day: at, job, only, limit });
    if (number !== asked) return;
    // A job which did not run today is shown on the day on which it last did.
    if (job && !address().day && !week.days[at].total && week.latest) {
      const last = dayKey(new Date(week.latest));
      if (last !== dayKey(today)) return go({ job, day: last }, true);
    }
    store.set({ week, shown: key, run: null, error: "", today });
    later(week.runs.some(r => r.status === "running") ? 1500 : 8000);
  } catch (e) {
    if (number !== asked) return;
    // What was read for another day or run must not stand under this one's name.
    const { week, shown, run: held } = store.get();
    const other = run && job ? held && (held.job !== job || held.run_id !== run) : held || (week && shown !== key);
    store.set({ error: (e as Error).message, ...(other ? { week: null, run: null } : {}) });
    later(3000);
  }
}

/** Show another day, job or run, with an address which Back and a reload know. */
export function go(to: { job?: string | null; run?: string | null; day?: string | null }, replace = false) {
  const q = new URLSearchParams();
  for (const key of ["job", "run", "day"] as const) if (to[key]) q.set(key, to[key]!);
  history[replace ? "replaceState" : "pushState"](null, "", "/history" + (String(q) && "?" + q));
  store.set({ limit: 200, only: null, refusal: "" });
  void load();
}

export function choose(only: "attention" | "success" | null) {
  store.set({ only });
  void load();
}

export function more() {
  store.set({ limit: store.get().limit + 200 });
  void load();
}

/** Go on with a failed run, or with what a run of all jobs has left. */
export async function resume(what: "resume_run" | "resume_all" | "accept_run" | "start", body: object, then?: () => void) {
  if (store.get().busy) return;
  store.set({ busy: true, error: "", refusal: "" });
  try {
    // A run of all jobs says which of them it would not go on with, and why.
    type Said = { refused?: Record<string, string>; error?: string; python_ask?: Asked };
    let said = await ask<Said>(what, { ...body, ask_python: true });
    // Python was off: asked first, and left off nothing is resumed.
    if (said.python_ask) said = (await askPython(said.python_ask)) ? await ask<Said>(what, body) : {};
    store.set({ refusal: Object.entries(said.refused ?? {}).map(([job, why]) => job + ": " + why).join(" ") });
    if (!store.get().refusal) then?.();
  } catch (e) {
    // An answer which was lost is told by what the run does now.
    if (!(e instanceof TypeError)) store.set({ refusal: (e as Error).message });
  }
  store.set({ busy: false });
  await load();
}

/** End the run which goes on, or give up the attempts which are left. */
export async function stop(d: Detail) {
  if (store.get().stopping) return;
  store.set({ stopping: true, error: "", refusal: "" });
  try {
    if (d.stop) await ask("line", { op: "stop", id: d.stop.id });
    else await ask("retry_stop", { job: d.job, run_id: d.run_id });
  } catch (e) {
    store.set({ refusal: (e as Error).message, stopping: false });
  }
  await load();
}

export function serverHeard(sentence: string) {
  if (store.get().error === sentence) store.set({ error: "" });
}

export function start() {
  addEventListener("popstate", () => {
    store.set({ run: null, only: null });
    void load();
  });
  document.addEventListener("visibilitychange", () => (document.hidden ? clearTimeout(timer) : void load()));
  document.title = t("runHistory") + " · Icebrewer";
  void load();
}
