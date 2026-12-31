// The one talk of this job with the AI: what was written and chosen, the request
// which runs, its turns and the open draft. Nothing of the job changes before
// Apply; an answer of an older request is thrown away.
import { pick as chooseAi } from "./pick/Pick";
import { headers } from "../api/client.ts";
import { readData, request } from "../core/server.ts";
import { codeFiles } from "../core/code-files.ts";
import { fill, lang, t } from "../core/i18n.ts";
import { arrange, overlaps, positionRows } from "../core/graph.ts";
import { startRun } from "../core/run.ts";
import { page } from "../core/session.ts";
import { checkpoint, dirty, emit, redraw, replaceGraph, serialize, state, on } from "../core/store.ts";
import { chooseFile } from "../dialogs/browse/chooseFile.tsx";
import { openSide } from "../editor/side.ts";
import { addSource, choiceQueue, dropSource, keptSteps, sourceName, stopping, turns as requests, hiddenIn } from "./model.ts";
import * as order from "./place.ts";
import { fromServer, merged, newKey, nextNumber, read, replyOf, write as keepTalk, type Held, type Turn } from "./talk.ts";
import type { Action, Answer, Draft, Model, Source, Sources, Suggestion, Why } from "./types.ts";

export type Mode = "create" | "suggest" | "change_step" | "change_job" | "repair";
export interface Told { id: string; name: string; first_row?: "names" | "found" | "data"; columns: { name: string; sent: string; off: boolean }[] }
export interface Preview { text: string; note?: string; model: Model; hidden: string[]; also: Source[]; names_only: boolean; sources: Told[] }
export interface About { text: string; can: string[]; ask: string[] }

const kept = "icebrewerAi:" + location.search;
/** A sentence, and what it was written for: a step, and a failed run. */
interface Sentence { text: string; step: string | null; failed: string | null }
const stored = (): Sentence => {
  try {
    const found = JSON.parse(sessionStorage.getItem(kept) ?? "null");
    if (typeof found?.text === "string") return found;
  } catch { /* nothing was kept */ }
  return { text: "", step: null, failed: null };
};

export const s = {
  /** Undefined until the server is asked; null where no AI is chosen. */
  model: undefined as Model | null | undefined,
  sources: null as Sources | null,
  sourcesFailed: "",
  chosen: [] as Source[],
  connection: "",
  text: stored().text,
  writtenFor: { step: stored().step, failed: stored().failed },
  /** The step whose chip the person took off. */
  off: null as string | null,
  /** The job whose talk is held here. */
  job: null as string | null,
  turns: [] as Turn[],
  /** Where the job stands in the order of what was applied from the talk. */
  place: order.start(),
  drafts: new Map<string, Held>(),
  /** The next sentence starts from the job, not from the open draft. */
  whole: false,
  /** The step chosen in the talk itself, where the canvas has none. */
  step: null as string | null,
  phase: "idle" as "idle" | "waiting",
  /** The request which runs. */
  running: null as null | { id: string; mode: Mode; text: string; from: string | null; asked: string },
  progress: null as Answer | null,
  since: 0,
  /** The open draft: what Apply applies and the next sentence goes on from. */
  id: "",
  mode: "create" as Mode,
  draft: null as Draft | null,
  why: null as Why | null,
  /** What went to the AI when it was asked again: the preview is the first
   * request only. */
  retried: [] as string[],
  /** The draft which the canvas shows. */
  view: null as string | null,
  suggestions: null as Suggestion[] | null,
  suggestId: "",
  picked: false,
  shown: [] as string[],
  choiceError: "",
  notice: "",
  applying: false,
  preview: null as Preview | { error: string } | null,
  unproven: false,
  previewing: false,
  about: null as About | null,
  /** Whether all who use this page see the talk, as without sign-in. */
  shared: false,
  /** The server keeps no more than the latest turns: older ones are gone. */
  trimmed: 0,
  /** An earlier sentence which was pressed while something else is written. */
  offer: null as string | null,
  /** The draft which is being worked out again. */
  opening: null as string | null,
};

let version = 0;
const listeners = new Set<() => void>();
export const subscribe = (l: () => void) => (listeners.add(l), () => void listeners.delete(l));
export const getVersion = () => version;
let storing = false;
export const tell = () => {
  version++;
  listeners.forEach((l) => l());
  if (storing || s.job === null) return;
  storing = true;
  queueMicrotask(() => {
    storing = false;
    keepTalk(s.job!, { turns: s.turns, drafts: [...s.drafts], base: s.id || null, view: s.view, open: true, place: { at: s.place.at, file: s.place.file } });
    try { sessionStorage.setItem("icebrewerAiChosen:" + s.job, JSON.stringify(s.chosen)); } catch { /* chosen again then */ }
  });
};

function keep() {
  try { sessionStorage.setItem(kept, JSON.stringify({ text: s.text, ...s.writtenFor })); } catch { /* kept here all the same */ }
}

/** The person writes: the sentence is for what the talk shows now. */
export function write(text: string) {
  s.writtenFor = text.trim() ? { step: scope().step, failed: failedStep() } : { step: null, failed: null };
  s.text = text;
  s.offer = null;
  keep();
  tell();
}

const call = async <T = Answer>(route: string, body: unknown, options?: RequestInit): Promise<T> =>
  readData<T>(await request(route, body, options));
/** A newer preview of this tab stops the older one, which the server still
 * calculates, also after a reload. */
function ofThisTab() {
  let tab: string = crypto.randomUUID();
  try {
    tab = sessionStorage.getItem("icebrewerAiTab") ?? tab;
    sessionStorage.setItem("icebrewerAiTab", tab);
  } catch { /* a reload is another tab then */ }
  return { headers: { "Content-Type": "application/json", "X-Icebrewer-Lang": lang(), "X-Icebrewer-Tab": tab } };
}
const silent = (route: string, body: unknown) => void call(route, body).catch(() => {});

/** The AI of the project, asked once, and again after a failed request. */
export async function connect() {
  try {
    s.model = (await call<{ ai: Model | null }>("ai", {})).ai ?? null;
  } catch {
    s.model = undefined;
  }
  tell();
}

export async function loadSources() {
  try {
    const found = await call<Sources & { error?: string }>("ai_job_sources", { job: job() });
    if (found.error) throw Error(found.error);
    s.sources = found;
    s.sourcesFailed = "";
    const chosen = found.connections.find((c) => c.name === (s.connection || found.connection));
    if (chosen) s.model = chosen;
  } catch (e: any) {
    s.sourcesFailed = e.message || t("aiNoServer");
  }
  tell();
}

export const jobName = () => {
  const found = state.job as any;
  return (typeof found === "string" ? found : found?.filename) ?? "";
};

/** The job in the address of the talk and of the description. */
const ofJob = () => {
  const found = state.job as any;
  return typeof found === "string" ? "?job=" + encodeURIComponent(found) : "?file=" + encodeURIComponent(found?.filename ?? "");
};
const talkAddress = () => "/api/ai/talk" + ofJob();

function open(id: string) {
  const held = s.drafts.get(id);
  s.id = id;
  s.draft = held?.draft ?? null;
  s.mode = (held?.mode as Mode) ?? "change_job";
  s.why = held?.why ?? null;
  s.retried = held?.retried ?? [];
  s.choiceError = s.notice = "";
}
function shut() {
  Object.assign(s, { id: "", draft: null, why: null, retried: [], picked: false, choiceError: "", notice: "", view: null });
}

/** The talk of the job which is open now: what this tab kept, then what the
 * server kept, which holds it over tabs and days. */
export async function loadTalk() {
  const name = jobName();
  if (name === s.job) return;
  if (s.job !== null) cancel();
  const at = ++epoch;
  s.job = name;
  const found = read(name);
  s.turns = found?.turns ?? [];
  s.place = order.start(found?.place?.at, found?.place?.file);
  s.drafts = new Map(found?.drafts ?? []);
  shut();
  s.about = null;
  s.suggestions = null;
  s.trimmed = 0;
  s.offer = s.opening = null;
  try { s.chosen = JSON.parse(sessionStorage.getItem("icebrewerAiChosen:" + name) ?? "[]"); } catch { s.chosen = []; }
  if (found?.base) open(found.base);
  if (found?.view && s.drafts.has(found.view)) s.view = found.view;
  reread();
  tell();
  try {
    const response = await fetch(talkAddress(), { headers: headers() });
    if (!response.ok || at !== epoch) return;
    const answer = await response.json();
    if (at !== epoch) return;
    const list = answer.turns;
    s.shared = !!answer.shared;
    if (!Array.isArray(list) || s.phase === "waiting") return;
    s.turns = merged(fromServer(list), s.turns);
    s.trimmed = list.length >= answer.keeps ? list.length : 0;
    if (s.id && !s.turns.some((x) => x.id === s.id)) shut();
    reread();
    tell();
  } catch { /* what this tab kept is shown */ }
}

/** What the job does and what can be asked of it, read from the job itself. */
let aboutOf = "";
export async function loadAbout() {
  const name = jobName(), steps = serialize();
  const key = JSON.stringify([name, steps]);
  if (key === aboutOf && s.about) return;
  aboutOf = key;
  let found: About | null = null;
  try {
    const present = dirty() || (state.job as any)?.fresh;
    const response = await fetch("/api/ai/about" + ofJob(), present
      ? { method: "POST", headers: headers(), body: JSON.stringify({ job: job(), steps, run_date: state.runDate }) }
      : { headers: headers() });
    if (response.ok) {
      const a = await response.json();
      if (!a.error) found = { text: a.text ?? "", can: a.can ?? [], ask: a.ask ?? [] };
    }
  } catch { /* said without it */ }
  if (!found && Object.keys(state.N).length) {
    // Without a description, the sentences made from the job's columns still help.
    const examples = await call<{ examples?: string[] }>("ai_job_examples", { mode: "change_job", job: job(), steps, run_date: state.runDate })
      .then((a) => a.examples ?? [], () => []);
    found = { text: "", can: examples, ask: [] };
  }
  if (key !== aboutOf) return;
  s.about = found ?? { text: "", can: [], ask: [] };
  tell();
}

export function connectAi() {
  void chooseAi((name) => {
    s.connection = "";
    s.model = undefined;
    void connect().then(() => (name && s.sources !== undefined ? loadSources() : undefined));
    tell();
  });
}

function job() {
  const found = state.job;
  return typeof found === "string" ? found : found ? { filename: found.filename, fresh: !!found.fresh } : null;
}

export const failedStep = () => {
  const key = state.lastFailure?.key;
  return key && state.N[key] && state.S[key] === "failed" ? key : null;
};

/** What the bar writes to: a step, the whole job, or a new one. */
export function scope(): { mode: Mode; step: string | null } {
  if (!Object.keys(state.N).length) return { mode: "create", step: null };
  const failed = failedStep();
  const at = state.sel ?? s.step, sel = at && state.N[at] ? at : null;
  // A sentence keeps its step when the step is no longer open, after a reload too.
  const own = !sel && s.text.trim() && s.writtenFor.step && state.N[s.writtenFor.step] && s.writtenFor.step !== failed ? s.writtenFor.step : null;
  if (own) return { mode: "change_step", step: own };
  if (failed && failed !== s.off && (!sel || sel === failed)) return { mode: "repair", step: failed };
  if (sel && sel !== s.off) return { mode: "change_step", step: sel };
  return { mode: "change_job", step: null };
}

/** Why Enter does not send the sentence: it was written for something else
 * than the talk shows. The send button does. */
export function held(): "failed" | "step" | null {
  if (!s.text.trim()) return null;
  const at = scope();
  if (at.mode === "repair" && s.writtenFor.failed !== at.step) return "failed";
  return at.mode === "change_job" && s.writtenFor.step && !state.N[s.writtenFor.step] ? "step" : null;
}

export function takeOff(step: string) {
  // Taken off by the person: the sentence is for the whole job now.
  if (s.writtenFor.step === step) { s.writtenFor = { ...s.writtenFor, step: null }; keep(); }
  s.off = step;
  if (s.step === step) s.step = null;
  if (state.sel === step) { state.sel = null; redraw(); }
  tell();
}

/** The draft which the next sentence goes on from. */
export const base = () => (s.whole || !s.id ? null : s.id);
/** How the next sentence is sent: going on from a draft it is of the whole job. */
export const sendMode = (): Mode => (!base() ? scope().mode : !Object.keys(state.N).length ? "create" : "change_job");

interface Asked { from?: string | null; as?: "change" | "why" }
/** A sentence of the talk says what it is about and the server picks the way;
 * without one the way is named, as for suggestions and a repair by one press. */
function body(mode: Mode, text: string, { from = null, as }: Asked = {}): Record<string, unknown> {
  const creating = mode === "create" || mode === "suggest";
  const sentence = !!text && mode !== "suggest";
  const found: Record<string, unknown> = sentence ? { text, job: job(), from, as: as ?? null } : { mode, job: job() };
  if (!sentence && mode !== "suggest") found.request = "";
  if (s.chosen.length) found.sources = s.chosen;
  if (sentence || !creating) Object.assign(found, { steps: serialize(), run_date: state.runDate });
  if (mode === "change_step") found.step = scope().step;
  if (mode === "repair" && !sentence) found.step = failedStep();
  if (mode === "suggest" && s.shown.length) found.avoid = s.shown;
  if (s.connection) found.connection = s.connection;
  return found;
}

/** Without a chosen file, a new job reads the project's own only where the
 * text stays on this computer. */
function sourcesFor(mode: Mode, found: Record<string, unknown>) {
  if (mode !== "create" || s.chosen.length || !s.model?.local || !s.sources) return found;
  const all: Source[] = [
    ...s.sources.files.map((f) => ({ kind: "file" as const, path: f.path })),
    ...s.sources.tables.map((x) => ({ kind: "table" as const, table: x.table })),
  ];
  return { ...found, sources: all.slice(0, 8) };
}

const turn = requests();
/** Goes up when the talk is cleared or is another job's: what was under way is
 * of the talk before. */
let epoch = 0;
let seen: { key: string; digest: string } | null = null;
let timer: ReturnType<typeof setTimeout> | undefined;

const say = (turn: Omit<Turn, "key" | "at">) => {
  const next: Turn = { key: newKey(), at: Date.now(), ...turn };
  s.turns = [...s.turns, next];
  return next;
};
/** What the person did, left in the talk. */
export const mark = (text: string) => void say({ who: "mark", text });

export interface How { text?: string; as?: "change" | "why"; from?: string | null }

export async function start(mode: Mode, how: How = {}) {
  if (s.phase === "waiting") return;
  const typed = how.text === undefined, text = (how.text ?? s.text).trim();
  // Sent with the repair by the person: it is for this failure now.
  if (mode === "repair" && typed && text) write(s.text);
  const from = how.from !== undefined ? how.from : mode === "suggest" ? null : base();
  const found = sourcesFor(mode, body(mode, text, { from, as: how.as }));
  if (seen?.key === JSON.stringify(found)) found.expect = seen.digest;
  const now = turn.next();
  queue.drop();
  const asked = text || (mode === "repair" ? t("talkFix") : fill(t("talkSuggest"), { names: s.chosen.map(sourceName).join(", ") }));
  // Suggestions are not kept by the server: the tab keeps both turns.
  const mine = say({ who: "me", text: asked, local: mode === "suggest" });
  const of = epoch;
  // Sent by a button, the sentence which stands in the box leaves it too.
  if (typed || (text && s.text.trim() === text)) { write(""); }
  if (mode !== "suggest") s.suggestions = null;
  Object.assign(s, { phase: "waiting", running: { id: "", mode, text, from, asked }, progress: null, since: Date.now(), whole: false, step: null, choiceError: "", notice: "" });
  openSide("ai");
  tell();
  let answer: Answer;
  // Another request on this computer: waited for, which Stop ends.
  for (;;) {
    try {
      answer = await call("ai_job_start", found);
    } catch {
      answer = { state: "failed", message: t("aiNoServer") };
    }
    if (!turn.is(now)) {
      // Stopped before the server said which request it is.
      if (answer.id) await call("ai_job_cancel", { id: answer.id }).catch(() => {});
      // Cleared meanwhile: what the server wrote of it goes too.
      if (of !== epoch) await forget();
      return;
    }
    if (answer.state !== "busy") break;
    s.progress = { state: "waiting", step: "busy_here" };
    tell();
    await new Promise((done) => setTimeout(done, 3000));
    if (!turn.is(now)) return;
  }
  if (s.running) s.running.id = answer.id ?? "";
  if (answer.id) mine.id = answer.id + "q";
  take(answer, now, 0);
}

/** An earlier sentence in the box again, where nothing else is written there;
 * else it is offered. Where a value was hidden before it was sent, the first
 * such name is selected: typing takes its place. */
export function reuse(text: string) {
  if (s.text.trim() && s.text !== text) {
    s.offer = text;
    return tell();
  }
  replaceText(text);
}
export function replaceText(text: string) {
  write(text);
  const box = document.getElementById("aiText") as HTMLTextAreaElement | null;
  if (!box) return;
  const name = hiddenIn(text)[0];
  // In the box before it is drawn again, so that what is typed next lands right.
  box.value = text;
  box.focus();
  box.setSelectionRange(name ? text.indexOf(name) : text.length, name ? text.indexOf(name) + name.length : text.length);
}

/** The sentence of a turn, asked once more. */
export const again = (at: Turn) => (at.asked ? start((at.mode as Mode) ?? sendMode(), { text: at.asked }) : undefined);
/** A question's answer, asked as a change of the job. */
export const asChange = (at: Turn) => start(Object.keys(state.N).length ? "change_job" : "create", { text: at.asked ?? "", as: "change" });
/** The same sentence, read the way the person picked. */
export const readAs = (at: Turn, as: "change" | "why") => start(Object.keys(state.N).length ? "change_job" : "create", { text: at.asked ?? "", as, from: as === "why" ? null : undefined });
export const askWhy = () => start(failedStep() ? "repair" : "change_job", { text: t("talkWhy"), as: "why", from: null });

/** One button of the answer to why a request did not work. */
export function act(a: Action, at: Turn) {
  if (a.kind === "again") void again(at);
  else if (a.kind === "model" || a.kind === "connect") connectAi();
  else if (a.kind === "open") look(a.step!);
  else if (a.kind === "add") {
    // The step which the person writes: its button under the flow.
    openSide(null);
    requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(`#lbs [data-kind="${a.step}"]`)?.click());
  }
  else if (a.kind === "source") {
    addChosen(a.source!);
    void again(at);
  } else if (a.kind === "data") {
    if (Object.keys(state.N).length) pickFile(() => void again(at));
    else openSide(null);
  } else {
    if (a.kind === "ask" || a.kind === "choice") {
      const step = a.scope === "step" ? state.sel ?? s.writtenFor.step : null;
      if (step && state.N[step]) { state.sel = step; s.off = null; }
      else if (state.sel) takeOff(state.sel);
      else s.off = failedStep();
      redraw();
      // What is written in the box meanwhile is not taken by a button.
      if (a.send) return void start(sendMode(), { text: a.text! });
      reuse(a.text!);
    }
    requestAnimationFrame(() => document.getElementById("aiText")?.focus());
  }
}

function hold(id: string, draft: Draft, mode: string, why: Why | null, retried: string[]) {
  s.drafts.delete(id);
  s.drafts.set(id, { draft, mode, why, retried });
  // As many as the server keeps.
  for (const old of [...s.drafts.keys()].slice(0, -8)) s.drafts.delete(old);
}

/** A draft which came: in its turn of the talk, open and on the canvas. */
function came(id: string, draft: Draft, mode: string, why: Why | null, retried: string[], more: Partial<Turn> = {}) {
  hold(id, draft, mode, why, retried);
  const known = turnOf(id);
  const n = more.n ?? known?.n ?? nextNumber(s.turns);
  const turn: Partial<Turn> = { who: "ai", id, mode, repair: mode === "repair", dropped: false, applied: false, ...more, n,
    title: draft.name ?? more.receipt?.changes?.[0] ?? known?.title ?? ([...draft.changes.added, ...draft.changes.changed].map((k) => String(draft.steps[k]?.title ?? k)).join(", ") || undefined) };
  if (known && known.kind !== "error") Object.assign(known, turn);
  else say({ kind: "change", text: "", ...turn } as Turn);
  s.picked = false;
  open(id);
  s.view = id;
}

function finish(answer: Answer) {
  const was = s.running!, id = answer.id || was.id;
  Object.assign(s, { phase: "idle", running: null, progress: null });
  const said = replyOf(answer as any);
  const mode = answer.mode ?? was.mode;
  const known = turnOf(id);
  if (said.kind === "answer" || said.kind === "same" || said.kind === "elsewhere") {
    // Only words: the draft which is open stays.
    const turn: Partial<Turn> = { who: "ai", kind: said.kind, id, text: said.reply?.text ?? "", base: said.base ?? was.from, reply: said.reply, gone: answer.gone as any, asked: was.asked, mode };
    if (known) Object.assign(known, turn);
    else say(turn as Turn);
    // An explanation of a failure may bring its repair along.
    if (answer.draft) came(id, answer.draft, "repair", answer.why ?? null, answer.sent ?? [], { receipt: said.receipt, n: said.n });
  } else if (answer.state === "ready" && answer.suggestions) {
    s.suggestions = answer.suggestions;
    s.suggestId = id;
    s.picked = false;
    s.shown = [...s.shown, ...answer.suggestions.map((c) => c.title)];
    say({ who: "ai", kind: "cards", text: fill(t("talkCards"), { n: answer.suggestions.length }), local: true });
  } else if (answer.state === "ready" && answer.draft) {
    came(id, answer.draft, mode, answer.why ?? null, answer.sent ?? [], { receipt: said.receipt, base: said.base ?? was.from, asked: was.asked, n: said.n, gone: answer.gone as any });
  } else {
    say({ who: "ai", kind: said.kind === "ask" ? "ask" : "error", id, text: "", end: answer as any, asked: was.asked, mode: was.mode, local: was.mode === "suggest" });
    // The sentence is given back.
    if (!s.text.trim() && was.text) write(was.text);
    if (answer.state === "no_model") s.model = null;
    // The draft it went on from is no longer held: asked again, it is of the job.
    if (answer.state === "gone" && was.from) s.whole = true;
  }
  tell();
}

function take(answer: Answer, now: number, lost: number) {
  if (answer.error) answer = { state: "failed", message: answer.error };
  if (answer.state === "waiting") {
    s.progress = answer;
    timer = setTimeout(async () => {
      let next: Answer;
      try {
        next = await call("ai_job_poll", { id: s.running!.id });
      } catch {
        if (!turn.is(now)) return;
        if (lost < 4) return take(answer, now, lost + 1);
        next = { state: "failed", message: t("aiNoServer") };
      }
      if (turn.is(now)) take(next, now, 0);
    }, 1000);
    tell();
  } else finish(answer);
}

/** "멈추기": the request ends, and its sentence comes back. */
export function cancel() {
  const was = s.running;
  if (s.phase !== "waiting" || !was) return;
  turn.next();
  clearTimeout(timer);
  if (was.id) silent("ai_job_cancel", { id: was.id });
  ended(was, "cancelled");
  if (s.draft) s.view = s.id;
  tell();
}

/** A request which ends without its answer: said in the talk, and the sentence
 * is given back. */
function ended(was: NonNullable<typeof s.running>, state: "cancelled" | "reloaded") {
  say({ who: "ai", kind: "error", id: was.id || undefined, text: "", end: { state }, asked: was.asked, mode: was.mode, local: state === "reloaded" || !was.id });
  Object.assign(s, { phase: "idle", running: null, progress: null });
  if (!s.text.trim() && was.text) write(was.text);
}

/** A page which is left takes its request with it. */
export function leaving() {
  const was = s.running;
  if (s.phase !== "waiting" || !was) return;
  turn.next();
  clearTimeout(timer);
  if (was.id) void fetch("/ai_job_cancel", { method: "POST", headers: headers(), body: JSON.stringify({ id: was.id }), keepalive: true });
  // Written at once: the page may be gone before anything else runs.
  const mine = s.turns.findLast((x) => x.who === "me");
  if (mine) { mine.local = true; mine.id = was.id ? was.id + "q" : undefined; }
  ended(was, "reloaded");
  if (s.job !== null) keepTalk(s.job, { turns: s.turns, drafts: [...s.drafts], base: s.id || null, view: s.view, open: true, place: { at: s.place.at, file: s.place.file } });
}

const turnOf = (id: string) => s.turns.find((x) => x.id === id && x.who === "ai" && x.kind !== "error");
export const numberOf = (id: string | null) => (id ? turnOf(id)?.n : undefined);
const draftWords = (key: "talkBack" | "talkDropped" | "talkApplied" | "talkUndone" | "talkRedone", n: number) =>
  fill(t(key), { n });

/** An answer of before, worked out again by the server without a model: the
 * rows of its draft or of its table. False where it cannot be. */
export async function reopen(id: string) {
  const at = turnOf(id), of = epoch;
  let answer: Answer;
  s.opening = id;
  tell();
  try {
    answer = await call("ai_job_open", { id, job: job(), steps: serialize(), run_date: state.runDate });
  } catch {
    answer = { state: "failed", message: t("aiNoServer") };
  }
  // Cleared, or another job, meanwhile: nothing of this answer is wanted.
  if (of !== epoch) return false;
  s.opening = null;
  if (answer.state !== "ready") {
    say({ who: "ai", kind: "error", text: "", end: (answer.error ? { state: "failed", message: answer.error } : answer) as any, asked: at?.asked, mode: at?.mode, local: true });
    tell();
    return false;
  }
  const said = replyOf(answer as any);
  if (at && said.reply) at.reply = said.reply;
  if (at) at.gone = answer.gone as any;
  if (answer.draft) {
    hold(id, answer.draft, said.kind === "answer" ? "repair" : answer.mode ?? "change_job", answer.why ?? null, answer.sent ?? []);
    if (at) Object.assign(at, { receipt: said.receipt ?? at.receipt, repair: said.kind === "answer", mode: answer.mode });
  }
  tell();
  return true;
}

/** "보기": the canvas shows that draft, which is then the open one: what is
 * applied and gone on from is what is seen. Null: the job as it is. */
export async function view(id: string | null) {
  if (id && !s.drafts.has(id) && !(await reopen(id))) return;
  if (id && s.drafts.has(id)) {
    open(id);
    s.whole = false;
  }
  s.view = id && s.drafts.has(id) ? id : null;
  tell();
}

/** "여기서 이어 하기". */
export async function goOnFrom(id: string) {
  if (!s.drafts.has(id) && !(await reopen(id))) return;
  open(id);
  s.whole = false;
  s.view = s.draft ? id : null;
  const at = turnOf(id);
  if (at) at.dropped = false;
  mark(draftWords("talkBack", at?.n ?? 1));
  tell();
  requestAnimationFrame(() => document.getElementById("aiText")?.focus());
}

/** "버리기": back to the cards where the draft was one of them. */
export async function discard() {
  queue.drop();
  const id = s.id, at = turnOf(id), picked = s.picked;
  if (at) at.dropped = true;
  s.drafts.delete(id);
  if (at?.n) mark(draftWords("talkDropped", at.n));
  shut();
  tell();
  if (picked) await call("ai_job_pick", { id, n: null }).catch(() => {});
  else silent("ai_job_drop", { id });
  document.getElementById("aiText")?.focus();
}

export async function pick(n: number) {
  if (s.picked || s.applying) return;
  const now = turn.next(), id = s.suggestId;
  s.picked = true;
  openSide("ai");
  tell();
  let answer: Answer;
  try {
    answer = await call("ai_job_pick", { id, n });
  } catch {
    answer = { state: "failed", message: t("aiNoServer") };
  }
  if (!turn.is(now)) return;
  if (answer.state === "ready" && answer.draft) {
    const said = replyOf(answer as any);
    came(id, answer.draft, "create", answer.why ?? null, [], { receipt: said.receipt, n: said.n });
    s.picked = true;
  } else {
    s.picked = false;
    say({ who: "ai", kind: "error", id, text: "", end: (answer.error ? { state: "failed", message: answer.error } : answer) as any, asked: s.turns.findLast((x) => x.who === "me")?.text, mode: "suggest", local: true });
  }
  tell();
}

/** One thing to do about a column which is gone, calculated on this computer. */
export async function mend(n: number, at: Turn) {
  if (s.phase === "waiting" || !at.id) return;
  const now = turn.next();
  Object.assign(s, { phase: "waiting", running: { id: at.id, mode: (at.mode as Mode) ?? "repair", text: "", from: null, asked: at.asked ?? "" }, progress: null, since: Date.now() });
  tell();
  let answer: Answer;
  try {
    answer = await call("ai_job_mend", { id: at.id, n });
  } catch {
    answer = { state: "failed", message: t("aiNoServer") };
  }
  if (turn.is(now)) take(answer, now, 0);
}

/** The step which reads the file is opened: its columns are there. */
export function look(step: string) {
  openSide(null);
  state.sel = step;
  s.off = null;
  redraw();
  tell();
}

export const queue = choiceQueue(async (id, value) => {
  const now = s.id, question = s.draft?.questions.find((q) => q.id === id);
  if (!question) return;
  const answer = await call("ai_job_choose", question.kind === "text" ? { id: now, question: id, value } : { id: now, question: id, choice: value })
    .catch((): Answer => ({ state: "failed", error: t("aiNoServer") }));
  // Another draft meanwhile: this answer is of the old one.
  if (now !== s.id || !s.draft) return;
  if (answer.error) s.choiceError = answer.error;
  else if (answer.draft) {
    const receipt = replyOf(answer as any).receipt;
    hold(now, answer.draft, s.mode, answer.why ?? null, s.retried);
    const at = turnOf(now);
    // The numbers of before are of another choice.
    if (at) at.receipt = receipt;
    open(now);
  } else say({ who: "ai", kind: "error", id: now, text: "", end: answer as any, asked: turnOf(now)?.asked, mode: s.mode, local: true });
}, tell);

export function choose(id: string, value: string) {
  s.choiceError = "";
  queue.add(id, value);
}

/** "새 대화": asked once by the page, then all is gone. */
export async function clearTalk() {
  const was = s.running;
  epoch++;
  turn.next();
  clearTimeout(timer);
  queue.drop();
  for (const id of s.drafts.keys()) silent("ai_job_drop", { id });
  s.drafts.clear();
  shut();
  Object.assign(s, { phase: "idle", running: null, progress: null, turns: [], place: order.start(), suggestions: null, whole: false, trimmed: 0, offer: null, opening: null });
  tell();
  // The request ends first, so that nothing of it is written afterwards.
  if (was?.id) await call("ai_job_cancel", { id: was.id }).catch(() => {});
  await forget();
  document.getElementById("aiText")?.focus();
}
const forget = () => fetch(talkAddress(), { method: "DELETE", headers: headers() }).then(() => {}, () => { /* gone here all the same */ });

export function addChosen(source: Source) {
  s.chosen = addSource(s.chosen, source);
  tell();
}
export function removeChosen(source: Source) {
  s.chosen = dropSource(s.chosen, source);
  tell();
}
export const pickFile = (then?: () => void) => chooseFile("", (path) => { addChosen({ kind: "file", path }); then?.(); });

/** The option of a question which opens the file chooser and asks again. */
export function pickOther(question: string, at: Turn) {
  const offered = question.slice("source:".length);
  chooseFile("", (path) => {
    s.chosen = addSource(s.chosen.filter((x) => (x.path ?? x.table!).split("/").pop()!.replace(/\.\w+$/, "") !== offered), { kind: "file", path });
    void again(at);
  });
}

/** `keep`: a choice made in the dialog, about what is sent. */
export async function showSend(keep?: object) {
  if (s.previewing) return;
  s.previewing = true;
  const mode = sendMode();
  const asked = s.chosen.length && !s.text.trim() && mode === "create" ? "suggest" : mode;
  const found = sourcesFor(asked, body(asked, s.text.trim(), { from: base() }));
  try {
    const answer = await call<Preview & { digest: string; error?: string; message?: string; state?: string }>("ai_job_preview", keep ? { ...found, keep } : found, ofThisTab());
    // Stopped: another page with the name of this tab asked after it.
    if (answer.state === "cancelled") s.preview = null;
    else if (answer.error || answer.message && !answer.text) s.preview = { error: answer.error || answer.message! };
    else {
      s.preview = answer;
      seen = { key: JSON.stringify(found), digest: answer.digest };
    }
  } catch {
    s.preview = { error: t("aiNoServer") };
  }
  s.previewing = false;
  tell();
}

/** Whether a draft which was not calculated still waits for a run to succeed. */
export async function lookUnproven() {
  try {
    const found = job() ? await call<{ unproven?: boolean }>("ai_job_unproven", { job: job() }) : {};
    s.unproven = !!found.unproven;
  } catch {
    return; // What was said stays said.
  }
  tell();
}

export function hideSend() {
  s.preview = null;
  tell();
}

/** An emptied name is said to be needed, and the earlier one is not applied
 * in its place. */
export function needName(missing: boolean) {
  const said = t("aiNameNeeded");
  if (missing) s.notice = said;
  else if (s.notice === said) s.notice = "";
  else return;
  tell();
}

const record = (id: string, applied: boolean) => void fetch("/api/ai/talk", { method: "POST", headers: headers(), body: JSON.stringify({ job: job(), id, applied }) }).catch(() => {});

/** The job's steps in one short text: where they stand on the canvas aside. */
function snapshot(graph = serialize()) {
  const text = JSON.stringify(Object.keys(graph).sort().map((k) => {
    const { x: _x, y: _y, ...step } = graph[k];
    return [k, step];
  }));
  let hash = 5381;
  for (let i = 0; i < text.length; i++) hash = (hash * 33 ^ text.charCodeAt(i)) >>> 0;
  return text.length + ":" + hash;
}

/** The tables which the saved job file writes. */
export function savedTables(): string[] {
  try {
    return Object.values<any>(JSON.parse(state.baseline!)).flatMap((x) => (x?.type === "load" && x.table ? [String(x.table)] : []));
  } catch {
    return []; // The file is not known.
  }
}

const applies = () => s.turns.flatMap((x) => (x.was && x.id ? [x.was] : []));

/** The talk says what a move of the job took out of it or brought back. */
function settle() {
  const done = s.turns.filter((x) => x.was && x.id).sort((a, b) => b.was!.seq - a.was!.seq);
  // The latest is taken back first, and said first; brought back, said last.
  const changed = done.filter((x) => order.isIn(s.place, x.was!.seq) !== !!x.applied);
  if (changed.length && !changed[0]!.applied) changed.reverse();
  for (const at of changed) {
    at.applied = !at.applied;
    record(at.id!, at.applied);
    mark(draftWords(at.applied ? "talkRedone" : "talkUndone", at.n ?? 1));
  }
  tell();
}

function reread() {
  if (!state.baseline) return;
  s.place = order.reread(applies(), s.place, snapshot(), dirty());
  settle();
}

/** The editor's undo and redo, its edits and its saves move the job's place. */
export function follow() {
  const off = [
    on("undone", (moved: { redo: boolean; before: Record<string, any>; bottom: boolean }) => {
      s.place = moved.redo ? order.redone(applies(), s.place, snapshot())
        : order.undone(applies(), s.place, snapshot(moved.before), snapshot(), moved.bottom);
      settle();
    }),
    on("edited", () => { s.place = order.edited(s.place); }),
    on("saved", () => { s.place = order.filed(s.place); tell(); }),
  ];
  return () => off.forEach((stop) => stop());
}

/** One undo step: the graph of the draft takes the place of the job's. */
export async function apply(run = false) {
  if (s.applying || !s.draft || state.busy) return;
  if ([...document.querySelectorAll<HTMLInputElement>(".aiQ.text input")].some((field) => !field.value.trim())) return needName(true);
  // The press which ends the typing of a name is a press on Apply too: what
  // was typed is calculated first, and that result is applied.
  if (queue.busy()) {
    const id = s.id, stops = stopping(s.draft).length;
    s.applying = true;
    tell();
    await queue.idle();
    s.applying = false;
    if (id !== s.id || !s.draft || s.choiceError || stopping(s.draft).length > stops) return tell();
  }
  // Code which is typed stays on the screen through Apply; Save writes it. Only
  // with the step gone would there be nowhere to save it from.
  if (codeFiles.dirty() && s.draft.changes.removed.some((step) => step.type === "python" || step.type === "collect")) {
    s.notice = t("aiSaveCodeFirst");
    return tell();
  }
  s.applying = true;
  tell();
  const id = s.id, draft = s.draft, of = epoch;
  let answer: Answer & { steps?: Record<string, any> };
  try {
    answer = await call("ai_job_apply", { id, steps: serialize(), run_date: state.runDate, job: job() });
  } catch {
    answer = { state: "failed", message: t("aiNoServer") };
  }
  s.applying = false;
  // Cleared meanwhile: the press on Apply still holds, the talk says nothing.
  if (of !== epoch && answer.state === "applied" && answer.steps) return put(answer.steps, draft);
  if (id !== s.id) return tell();
  // The server holds a draft for a while only: it is worked out again, to be
  // looked at before it is applied.
  if (answer.state === "gone" && await reopen(id)) {
    open(id);
    s.view = id;
    s.notice = t("talkLookAgain");
    return tell();
  }
  if (answer.state !== "applied" || !answer.steps) {
    say({ who: "ai", kind: "error", text: "", end: (answer.error ? { state: "failed", message: answer.error } : answer) as any, asked: turnOf(id)?.asked, mode: s.mode, local: true });
    // A draft of another state of the job cannot be applied any more.
    if (["changed", "gone", "outdated"].includes(answer.state)) { s.drafts.delete(id); shut(); }
    return tell();
  }
  const before = snapshot(), seq = order.nextSeq(s.place);
  put(answer.steps, draft);
  // What was undone cannot be redone now: it gives its place to this one.
  for (const x of s.turns) if (x.was && x.was.seq >= seq) Object.assign(x, { was: undefined, applied: false });
  if (draft.not_calculated) void lookUnproven();
  const at = turnOf(id);
  if (at) Object.assign(at, { applied: true, was: { seq, before, after: snapshot() } });
  s.place = order.applied(s.place);
  mark(draftWords("talkApplied", at?.n ?? 1));
  s.drafts.delete(id);
  shut();
  Object.assign(s, { suggestions: null, chosen: [], shown: [] });
  s.about = null;
  tell();
  // The button which was pressed is gone: the keyboard goes to the line.
  requestAnimationFrame(() => { if (document.activeElement === document.body) document.getElementById("aiText")?.focus(); });
  if (run) void startRun(false, null);
}

function put(steps: Record<string, any>, draft: Draft) {
  const before = state.N, open = state.sel;
  replaceGraph(steps, page.otherNames());
  state.N = Object.assign(Object.create(null), keptSteps(before, state.N, draft));
  // The server gives no place to a new step.
  const fresh = Object.keys(state.N).filter((k) => !Number.isFinite(state.N[k].x) || !Number.isFinite(state.N[k].y));
  if (fresh.length) {
    const copy = Object.assign(Object.create(null), ...Object.entries(state.N).map(([k, n]) => ({ [k]: { ...n, y: Number.isFinite(n.y) ? n.y : 0 } })));
    state.B2 = positionRows(copy);
    arrange({ N: copy, E: state.E }, state.B2);
    positionRows(copy);
    for (const k of fresh) Object.assign(state.N[k], { x: copy[k].x, y: copy[k].y });
    state.B2 = positionRows(state.N);
    if (overlaps(state.N)) arrange(state, state.B2);
  }
  // The open step which the draft keeps stays open, so that what is half
  // written in it is still there and nothing is asked.
  state.sel = open && state.N[open] && state.N[open] === before[open] ? open : null;
  checkpoint();
  redraw();
  emit("arranged");
}
