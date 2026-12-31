// A range of dates: what the run dialog asks, and what is known of one which runs.
import { readData, send } from "../api/client.ts";
import { askPython, type Asked } from "../core/python-ask.ts";
import { t } from "../core/i18n.ts";
import { createStore } from "../core/pageStore.ts";
import { rdShort } from "../core/runDate.ts";

export type DayStatus = "waiting" | "running" | "retrying" | "success" | "skipped" | "failed" | "notrun" | "partial";
export interface Wait { attempt: number; times: number; at: string; said?: string }
export interface Day {
  date: string;
  status: DayStatus;
  rows?: number | null;
  retry?: Wait;
  run_id?: string;
  /** Of a day which was stopped half way. */
  loaded?: string;
  rest?: string;
  /** How long the day took, where this server ran it. */
  seconds?: number;
}
export interface Range {
  id: string;
  job: string;
  first: string;
  last: string;
  status: "running" | "done" | "failed" | "stopped";
  stopping: boolean;
  /** A table is being written, and Stop lets that finish. */
  writing?: boolean;
  days: Day[];
  failed_day: string | null;
  reason: string | null;
  /** Days which had succeeded are run too. */
  again?: boolean;
}
export interface Chosen { first: string; last: string; again?: boolean }

interface Reply { error?: string; already_running?: boolean; days?: Day[]; range?: Range | null; python_ask?: Asked }

async function ask(action: string, body: unknown) {
  const reply = await readData<Reply>(await send(action, body));
  if (reply.error) throw new Refused(reply.error);
  return reply;
}
/** What the server said no to, as distinct from an answer which never came. */
class Refused extends Error {}

/** How long is left until a run is tried again. */
export function waitText(wait: Wait, now = Date.now()) {
  const values = { attempt: wait.attempt, times: wait.times };
  const left = Math.ceil((Date.parse(wait.at) - now) / 1000);
  if (left <= 0) return t("rtSoon", values);
  const span = left < 60 ? t("rtSeconds", { n: left }) : t("rtMinutes", { n: Math.ceil(left / 60) });
  return t("rtNext", { ...values, wait: span });
}

export const dayText = (day: string, other: string) => (day.slice(0, 4) === other.slice(0, 4) ? rdShort(day) : day);

// ---- the run dialog ----
export const form = createStore({
  on: false,
  first: "",
  last: "",
  days: null as Day[] | null,
  refusal: "",
  again: false,
  /** Some day has run before, so there is something to say about running it again. */
  ran: false,
});
let formJob: unknown = null,
  asked = 0;

/** A dialog which opens asks for one day, as it always did. */
export function openForm(job: unknown) {
  formJob = job;
  asked++;
  form.set({ on: false, first: "", last: "", days: null, refusal: "", again: false, ran: false });
}

function plan() {
  const { on, first, last, again: redo } = form.get(), mine = ++asked;
  form.set({ days: null, refusal: "" });
  if (!on || !first || !last) return;
  const again = () =>
    ask("range_plan", { job: formJob, from: first, to: last, again: redo }).then(
      reply => {
        const days = reply.days ?? [];
        if (mine === asked) form.set({ days, ran: redo || days.some(day => day.status === "skipped") });
      },
      error => {
        if (mine !== asked) return;
        if (error instanceof Refused) form.set({ refusal: error.message });
        // A lost answer is asked again while the question is on screen.
        else setTimeout(() => mine === asked && document.querySelector("#rdRun[open]") && again(), 2000);
      },
    );
  again();
}

export function toggle(day: string) {
  const on = !form.get().on;
  form.set({ on, first: day, last: day, again: false, ran: false });
  plan();
}
export function setFirst(first: string) {
  if (!form.get().on || first === form.get().first) return;
  form.set({ first });
  plan();
}
export function setLast(last: string) {
  form.set({ last });
  plan();
}

export function setAgain(again: boolean) {
  form.set({ again });
  plan();
}

/** The range asked for, once the server has said it may run. */
export const chosen = (): Chosen | null => {
  const { on, first, last, days, again } = form.get();
  return on && days && toRun(days) ? { first, last, again } : null;
};
const toRun = (days: Day[]) => days.filter(day => day.status !== "skipped").length;

/** What stands under the dates: why not, or which days are passed over. */
export function formNote({ days, refusal }: ReturnType<typeof form.get>) {
  if (refusal) return refusal;
  const skipped = (days ?? []).filter(day => day.status === "skipped");
  if (!skipped.length) return "";
  if (skipped.length === days!.length) return t("rgNone");
  if (skipped.length > 1) return t("rgSkipMany", { count: skipped.length });
  const date = dayText(skipped[0].date, form.get().first);
  // Korean reads the last digit aloud, which decides the particle.
  return "013678".includes(date.slice(-1)) ? t("rgSkipEun", { date }) : t("rgSkipNeun", { date });
}

export function goText({ days }: ReturnType<typeof form.get>) {
  if (!days) return t("run");
  const count = toRun(days);
  return count === 1 ? t("rgGoOne") : t("rgGo", { count });
}
export const goReady = ({ on, days }: ReturnType<typeof form.get>) => !on || (!!days && toRun(days) > 0);

// ---- the range which runs ----
export const view = createStore({
  job: null as unknown,
  title: "",
  range: null as Range | null,
  open: false,
  /** A request of a button is on its way. */
  busy: false,
  error: "",
  /** The wait which was last asked to end, as run and attempt. */
  hurried: "",
});
let timer: ReturnType<typeof setTimeout> | undefined,
  watched = 0;

function follow(mine: number) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const { job, range, open } = view.get();
    try {
      const reply = await ask("range_status", { job });
      if (mine !== watched) return;
      view.set({ range: reply.range ?? null });
      if (reply.range?.status === "running") follow(mine);
      // Why it is gone: the server which ran it was started again.
      else if (!reply.range && range && open) view.set({ open: false });
    } catch {
      if (mine === watched) follow(mine);
    }
  }, 1000);
}

function show(job: unknown, title: string, range: Range | null, open: boolean) {
  const mine = ++watched;
  view.set({ job, title, range, open, busy: false, error: "", hurried: "" });
  if (range?.status === "running") follow(mine);
  else clearTimeout(timer);
}

/** The question before the first day. Set by core/run.ts on the editor page. */
export const gate = { may: async (_first: string, _last: string): Promise<boolean> => true };

/** Start a range and show it. Throws what the server refused. */
export async function start(job: unknown, title: string, { first, last, again = false }: Chosen) {
  if (view.get().busy || !(await gate.may(first, last)) || view.get().busy) return false;
  view.set({ busy: true });
  try {
    let range: Range | null = null;
    try {
      const body = { job, from: first, to: last, again };
      let reply = await ask("range_start", { ...body, ask_python: true });
      if (reply.python_ask) {
        if (!(await askPython(reply.python_ask))) return false;
        reply = await ask("range_start", body);
      }
      range = reply.range ?? null;
    } catch (error) {
      if (error instanceof Refused) throw error;
      // The answer was lost: the range may have begun.
      range = (await ask("range_status", { job })).range ?? null;
      if (!range || range.first !== first || range.last !== last || !range.again !== !again) throw error;
    }
    show(job, title, range, true);
    return true;
  } finally {
    view.set({ busy: false });
  }
}

/** Look for a range of this job, as after a reload. One which runs is shown. */
export async function look(job: unknown, title: string, open?: boolean) {
  if (view.get().busy) return;
  try {
    const range = (await ask("range_status", { job })).range ?? null;
    if (range) show(job, title, range, open ?? range.status === "running");
  } catch {
    // Asked again when the page is loaded again or the link is pressed.
  }
}

/** What an ended range said is left behind once something else is run. */
export function forget() {
  const { range } = view.get();
  if (!range || range.status === "running") return;
  watched++;
  view.set({ range: null, open: false });
}

/** The days whose tables are in, those next to each other written as one span. */
export function loadedText(found: Range) {
  const spans: string[][] = [];
  let open = false;
  for (const { date, status } of found.days) {
    const loaded = status === "success" || status === "skipped";
    if (loaded && open) spans[spans.length - 1][1] = date;
    else if (loaded) spans.push([date, date]);
    open = loaded;
  }
  const short = (date: string) => dayText(date, found.first);
  const days = spans.map(([from, to]) => (from === to ? short(from) : `${short(from)} ~ ${short(to)}`)).join(", ");
  return days ? t("rgLoadedDays", { days }) : t("rgLoadedNone");
}

/** What a day which was stopped half way has loaded, and what it has not. */
export const partText = (day: Day, first: string) =>
  t("rgPart", { date: dayText(day.date, first), loaded: day.loaded ?? "", rest: day.rest ?? "" });

/** Where Stop left a range, or nothing where every day had its turn. */
export function stoppedText(found: Range) {
  const next = found.days.find(day => day.status === "notrun");
  const part = found.days.find(day => day.status === "partial");
  if (found.status !== "stopped" || !(next || part)) return "";
  return [
    next && t("rgStoppedByYou", { date: dayText(next.date, found.first) }),
    part && partText(part, found.first),
    loadedText(found),
  ].filter(Boolean).join(" ");
}

export const close = () => view.set({ open: false });
export const reopen = () => view.set({ open: true });

export async function stop() {
  const { job, range } = view.get();
  if (!range) return;
  view.set({ range: { ...range, stopping: true }, error: "" });
  try {
    await ask("range_stop", { job, id: range.id });
  } catch (error) {
    view.set({ range: { ...view.get().range!, stopping: false }, error: (error as Error).message });
  }
}

/** Days which are run, the one which is at work and its place among them. */
export function progress(found: Range) {
  const asked = found.days.filter(day => day.status !== "skipped");
  const now = asked.findIndex(day => day.status === "running" || day.status === "retrying");
  const done = asked.filter(day => day.status === "success").length;
  return { asked, now, nth: now >= 0 ? now + 1 : Math.min(done + 1, asked.length), total: asked.length };
}

export const hurry = (day: Day) => `${day.run_id}:${day.retry?.attempt}`;

/** End the wait of a day, which is then tried at once. */
export async function retryNow(day: Day) {
  const { job, hurried } = view.get();
  if (hurried === hurry(day)) return;
  view.set({ hurried: hurry(day), error: "" });
  try {
    await ask("retry_now", { job, run_id: day.run_id });
  } catch (error) {
    // Asked again by the button, since the answer may have been lost.
    view.set({ hurried: "", error: (error as Error).message });
  }
}

export async function resume() {
  const { job, title, range } = view.get();
  if (!range) return;
  view.set({ error: "" });
  // Days asked to run again which had their turn are not run once more.
  const left = range.again && range.days.find(day => ["failed", "notrun", "partial"].includes(day.status));
  try {
    await start(job, title, left ? { ...range, first: left.date } : range);
  } catch (error) {
    view.set({ error: (error as Error).message });
  }
}
