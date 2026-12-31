// The one state of the editor. The objects in it are changed in place, then
// every listener is told at once; `version` tells React that something changed.
// Nothing here may touch the page.
import { codeFiles } from "./code-files.ts";
import { renameTable, tableNames } from "./sql-names.ts";
import { has } from "./can.ts";
import { bandOf, kindText } from "./kinds.ts";
import { arrange, checkBefore, connect, inputsOf, linkProblem, newStep, overlaps, positionRows, rawAppends, reach, vacate, modeFor, edge, takeOutput } from "./graph.ts";
import { fill, t } from "./i18n.ts";
import { freeId, openGraph, serialize as write, sourceTitle, suggestedId } from "./model.ts";
import { nameMap, parseData } from "./values.ts";
import type { Edge, Kind, RunDate, Step, Steps } from "./types.ts";
import type { Line } from "../api/types.ts";

export type Tab = "main" | "search";

export interface State {
  job: string | { filename: string; fresh?: boolean } | null;
  /** The job as the run history knows it. */
  historyJob: string;
  revision: string | null;
  /** The graph key of the saved job; null until it is opened. */
  baseline: string | null;
  N: Steps;
  E: Edge[];
  /** Run state by step: new, need, running, success, failed... */
  S: Record<string, string>;
  sel: string | null;
  /** The chosen line, an index into E. */
  es: number | null;
  tab: Tab;
  /** The chosen snapshot of the table. */
  pick: number | null;
  runDate: RunDate | null;
  savedRunDate: RunDate | null;
  busy: boolean;
  /** The text beside the job's name. */
  msg: string;
  /** Where the serve band begins. */
  B2: number;
  /** Set by the canvas. */
  canvasW: number;
  /** The chosen step was only clicked: nothing is read for it from a database
   * or a server until its settings are touched. */
  looking: boolean;
  /** The tables are kept by a server, not in the project folder. */
  remoteCatalog: boolean;
  /** Finish was pressed: required settings show their messages. */
  validating: boolean;
  connections: string[];
  connectionKinds: Record<string, any>;
  /** Code files which a new step may not take: they are there or a job names them. */
  codeTaken: string[];
  // ---- the file, the draft and the run (core/session.ts) ----
  /** The red sentence over the canvas, and its title. */
  alert: string;
  alertTitle: string;
  notice: string;
  /** The job's name with its catalog, beside the home link. */
  title: string;
  /** The first open failed: the page is inert. */
  unopened: boolean;
  /** The job is long in opening: said, with what the reader can do. */
  openSlow: boolean;
  /** A request of the user is under way; the canvas and the settings are inert. */
  inert: boolean;
  /** The file is gone and nothing is left to save: the sentence. */
  gone: string;
  /** Sentences of the draft: the bar, its error state, the button, the top bar. */
  draft: { message: string; error: boolean; discard: boolean; kept: string; stored: boolean; who: string; take?: boolean };
  conflict: { detail: string; loadDisabled: boolean; draft: boolean; by: string; differs: any } | null;
  /** Said where the file on disk is no longer the one shown. */
  changed: string | null;
  /** The file was read again: Run waits for a review of these destinations. */
  review: { destinations: string } | null;
  rawConflict: string;
  /** What was just removed or changed by itself: undoing it is offered for a moment. */
  removed: string;
  checkingInsert: boolean;
  liveRun: any;
  localRun: boolean;
  following: boolean;
  /** This job is loaded, and the run goes on with the jobs after it. */
  after: boolean;
  /** The line of this computer, and the ID of this job in it. */
  line: Line | null;
  lineJob: string | null;
  /** The entry of the line which was cancelled and has not left it yet. */
  leaving: string;
  /** A run of this page has taken the file, and goes on by itself. */
  apart: boolean;
  /** The user edits while the job runs. */
  editing: boolean;
  runs: any[];
  /** The run recorded last when a run was asked for here. */
  runBefore: string;
  /** The last run's outcome box, and the step it failed on. */
  outcome: any;
  lastFailure: any;
  /** What the last run of this page wrote, by step. */
  receipt: Record<string, any> | null;
  /** How many steps the latest run had: only the progress answer lists them. */
  counted: { run: string; steps: number } | null;
  written: Set<string>;
  /** The progress shown is of this very graph. */
  liveMatched: boolean;
  /** The step whose progress the live panel shows. */
  inspectLive: string | null;
}

export const state: State = {
  job: null, historyJob: "", revision: null, baseline: null,
  N: Object.create(null), E: [], S: Object.create(null),
  sel: null, es: null, tab: "main", pick: null, looking: true, remoteCatalog: false,
  runDate: null, savedRunDate: null,
  busy: false, msg: "", B2: 386, canvasW: 2000, validating: false, connections: [], connectionKinds: {}, codeTaken: [],
  alert: "", alertTitle: "", notice: "", title: "", unopened: false, openSlow: false, inert: false, gone: "",
  draft: { message: "", error: false, discard: false, kept: "", stored: false, who: "" },
  conflict: null, changed: null, review: null, rawConflict: "", removed: "", checkingInsert: false,
  liveRun: null, localRun: false, following: false, after: false, line: null, lineJob: null, leaving: "", apart: false, editing: false, runs: [], runBefore: "",
  outcome: null, lastFailure: null, receipt: null, counted: null, written: new Set(), liveMatched: false, inspectLive: null,
};

// One which fails is reported, and the others are still told: the draft is
// written by one of them.
function tell(listener: () => void) {
  try {
    listener();
  } catch (error) {
    (globalThis.reportError ?? console.error)(error);
  }
}

let version = 0;
const listeners = new Set<() => void>();
export const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
export const getVersion = () => version;

/** Tell the page that something in the state changed. */
export function redraw() {
  state.B2 = positionRows(state.N);
  // Run, Preview and Save job stay off while this stands.
  const raw = rawAppends(state.N, state.E);
  state.rawConflict = raw.length ? t("rawAppendBlocked").replace("{table}", () => raw.join(", ")) : "";
  version++;
  listeners.forEach((listener) => tell(listener));
}

// What other parts of the core do after an edit, and the canvas after an action.
export type Event =
  | "edited"   // the graph changed by the user: clear results, keep the draft
  | "amended"  // the editor filled something in: keep the draft
  | "added"    // detail: the new step's key, to scroll to it
  | "selected" // detail: the key of a step which the page chose for the user
  | "removed"  // detail: the sentence which offers the undo
  | "typed"    // code in a file of its own differs from its file, or no longer does
  | "opened" | "arranged" | "saved"
  | "undone"; // detail: { redo, before: the graph until then, bottom: nothing is left to undo }
const hooks = new Map<Event, Set<(detail?: any) => void>>();
export function on(event: Event, hook: (detail?: any) => void) {
  let set = hooks.get(event);
  if (!set) hooks.set(event, (set = new Set()));
  set.add(hook);
  return () => void set.delete(hook);
}
export const emit = (event: Event, detail?: unknown) => hooks.get(event)?.forEach((hook) => tell(() => hook(detail)));

// A number which stays with a step through renames and undo. Used as React key.
const ids = new WeakMap<Step, number>();
let lastId = 0;
export function stepId(n: Step) {
  let id = ids.get(n);
  if (!id) ids.set(n, (id = ++lastId));
  return id;
}

export const serialize = (draft = false) => write(state, draft);

/** What a run or a preview says of a step. Everything else on a step is the
    user's, so that a new setting cannot be left out of what counts as an edit. */
export const RAN = ["record", "v", "r", "h", "error", "sn", "cur", "previousError"];
/** How a panel shows a step: what is open in it, and what it offers. */
const VIEW = ["sqlMode", "opened", "beforeDate", "suggestedKey", "tableKind", "typingTable", "repair"];

/** Everything the user can edit, as one text: what undo keeps. */
export function configuration() {
  const nodes = Object.entries(state.N).map(([k, step]) =>
    [k, Object.fromEntries(Object.keys(step).filter((name) => !RAN.includes(name) && !VIEW.includes(name)).sort()
      .map((name) => [name, name === "s" && step.t === "chk" ? null : step[name]]))]);
  return JSON.stringify(state.runDate ? [nodes, state.E, state.runDate] : [nodes, state.E]);
}

/** What "unsaved" is measured by. */
export function graphKey() {
  const steps = serialize(true);
  if (state.runDate) steps.$run_date = state.runDate;
  return JSON.stringify(steps);
}
export const dirty = () => !!state.baseline && graphKey() !== state.baseline;

// ---- the job's undo ----
const previousEdits: string[] = [], futureEdits: string[] = [];
let present: string | null = null, typing: unknown = null;
export const history = { previous: previousEdits, future: futureEdits, get present() { return present; }, set present(v) { present = v; } };

/** Start undo anew at the graph as it is. */
export function resetHistory() {
  previousEdits.length = futureEdits.length = 0;
  present = configuration();
  typing = null;
}

/** A field lost focus: the next edit of it is a new undo step. */
export const endTyping = () => void (typing = null);

/** A step put before a SQL step, or taken out from before it: the SQL reads
 * the new input by its name, where the name can be changed for certain. */
function followNames(before: Edge[]) {
  for (const [key, n] of Object.entries(state.N)) {
    if (n.t !== "sql") continue;
    const was = inputsOf(before, key), is = inputsOf(state.E, key);
    const gone = was.filter((k) => !is.includes(k)), came = is.filter((k) => !was.includes(k));
    if (gone.length !== 1 || came.length !== 1) continue;
    const [old] = gone, [next] = came;
    // Put in between, or taken out: not a line drawn to something else.
    if (!(state.N[old] ? reach(state.E, old, next) : reach(before, next, old))) continue;
    const sql = renameTable(n.c[0][1], old, next);
    if (sql !== null) n.c[0][1] = sql;
  }
}

/** What to change where a SQL step still reads another step of the job which is
 * none of its inputs: a run has only the inputs, so it would fail there. Any
 * other word is left to the engine, which says what is wrong with the SQL. */
export function strayName(key: string): string {
  const n = state.N[key];
  if (n?.t !== "sql") return "";
  const inputs = inputsOf(state.E, key);
  const name = inputs.length ? tableNames(n.c[0][1]).find((name) => state.N[name] && !inputs.includes(name)) : undefined;
  return name ? fill(t("sqlNotInput"), { name, inputs: inputs.join(", ") }) : "";
}

/** Call after a change of the user. Edits of one `field` are one undo step. */
export function checkpoint(field?: unknown) {
  if (state.busy || present === null) return false;
  // As the old draw() did before it looked for a change.
  state.B2 = positionRows(state.N);
  // Part of the same edit, so that one undo takes both back.
  followNames(JSON.parse(present)[1]);
  const now = configuration();
  if (now === present) return false;
  if (!field || typing !== field) previousEdits.push(present);
  if (previousEdits.length > 60) previousEdits.shift();
  typing = field;
  present = now;
  state.validating = false;
  futureEdits.length = 0;
  state.msg = "";
  emit("edited");
  return true;
}

/** What the code takes is known now: a way of loading which the editor chose,
 * and nobody has changed, follows it. The other way would be refused at a run. */
export function fitModes() {
  let changed = false;
  for (const [key, n] of Object.entries(state.N)) {
    if (n.t !== "load" || !n.fitted || n.c[1][1] !== n.fitted) continue;
    const mode = modeFor(state, key);
    if (mode === n.fitted) continue;
    n.c[1][1] = n.fitted = mode;
    changed = true;
  }
  if (changed) amendEdit();
}

/** The server's name for the file of a new step, in place of the one the page
 * made up, also in what undo keeps. */
export function renameCode(was: string, now: string) {
  const step = Object.values(state.N).find((n) => (n.t === "py" || n.t === "collect") && n.c[0][1] === was);
  if (!step) return;
  const put = (kept: string) => kept.split(JSON.stringify(was)).join(JSON.stringify(now));
  for (const list of [previousEdits, futureEdits]) list.forEach((kept, i) => (list[i] = put(kept)));
  step.c[0][1] = now;
  codeFiles.moved(was, now);
  amendEdit();
}

/** What the editor fills in by itself is part of the user's last edit. */
export function amendEdit() {
  present = configuration();
  emit("amended");
  redraw();
}

/**
 * The way to change the graph. Change `state` in `change`; the edit is then kept
 * for undo and the page told, before this returns. Typing into one box gives
 * one `field` name (the step key and the box), so that it is one undo step.
 */
export function edit(change: () => void, field?: string) {
  change();
  checkpoint(field);
  redraw();
}

export function undoEdit(redo = false) {
  const source = redo ? futureEdits : previousEdits;
  if (!source.length || state.busy || state.liveRun || !has("jobs.edit")) return;
  const before_ = serialize();
  (redo ? previousEdits : futureEdits).push(present!);
  const [nodes, edges, rule] = parseData<any>(source.pop()!);
  state.runDate = rule ?? null;
  const before = state.N;
  state.N = nameMap(nodes);
  for (const k in state.N) if (before[k] && ids.has(before[k])) ids.set(state.N[k], ids.get(before[k])!);
  state.E = edges;
  state.S = Object.create(null);
  // A new source's ID follows its file or table name. The step which the change
  // renamed is still the open one, in the same place.
  if (state.sel !== null && !state.N[state.sel]) {
    const open = before[state.sel];
    state.sel = (open && Object.keys(state.N).find((k) => !before[k] && state.N[k].t === open.t && state.N[k].x === open.x && state.N[k].y === open.y)) || null;
    // Its number goes with it, so that its panel keeps its boxes and the focus.
    if (state.sel !== null && ids.has(open)) ids.set(state.N[state.sel], ids.get(open)!);
  }
  state.es = state.pick = null;
  state.validating = false;
  typing = null;
  present = configuration();
  emit("undone", { redo, before: before_, bottom: !redo && !previousEdits.length });
  redraw();
}

// ---- choosing ----
/** How often a card or a tab was opened. A read which failed is asked again then. */
/** How often a step was opened, and how often when Run was last pressed. */
export const opens = { count: 0, atRun: 0 };
// Reads which wait until the user turns from looking at a step to its settings.
let held: { go: () => void; drop: () => void }[] = [];
/** ``drop`` where another step is chosen first. */
export const untilUsed = () => new Promise<void>((go, drop) => held.push({
  go,
  // Never asked, which is no failure to tell of.
  drop: () => drop(Object.assign(Error(t("tbNoAnswer")), { name: "NotAsked" })),
}));
function release(go: boolean) {
  const was = held;
  held = [];
  for (const h of was) go ? h.go() : h.drop();
}
/** The user turned to the settings of the chosen step. */
export function use() {
  state.looking = false;
  release(true);
}

/** Choose a card. */
export function choose(k: string) {
  forgetRefusal();
  if (state.sel != k) {
    state.tab = "main";
    state.pick = null;
    state.looking = true;
    release(false);
  }
  state.sel = k;
  state.es = null;
}
export function selectStep(k: string) {
  choose(k);
  state.validating = false;
  opens.count++;
  redraw();
  emit("selected", k);
}
export function selectLine(index: number | null) {
  forgetRefusal();
  state.es = index;
  redraw();
}
export function setTab(tab: Tab) {
  state.tab = tab;
  state.validating = false;
  opens.count++;
  redraw();
}

// ---- the graph ----
/** `set` writes what a new step is added with, so that one undo takes both back. */
export function add(kind: Kind, x: number, y: number, from?: string, between?: Step["insert"], placing?: Step["placing"], dropped?: { line?: number }, set?: (step: Step) => void) {
  if (!has("jobs.edit")) return state.sel ?? "";
  const job = String((state.job as { filename?: string } | null)?.filename ?? state.job ?? "");
  const { k, step } = newStep(state, kind, x, y, from, state.B2, state.canvasW, !!dropped, { job, taken: state.codeTaken });
  state.N[k] = step;
  if (between) step.insert = between;
  if (placing) step.placing = placing;
  state.S[k] = "new";
  // Put on a line, the step takes the table which that line took.
  const under = between ? state.E.find((e) => e[0] === between.a && e[1] === between.b) : dropped?.line !== undefined ? state.E[dropped.line] : undefined;
  if (from) {
    state.E.push(edge(from, k, under?.[0] === from ? under[2] : undefined));
    takeOutput(state, from, k);
  }
  // Let go on a line, it stands there at once: the next step reads it, in the same place.
  if (dropped?.line !== undefined) state.E[dropped.line] = [k, state.E[dropped.line][1]];
  state.sel = k;
  state.es = null;
  state.tab = "main";
  // A step which was just added is being set.
  use();
  state.msg = "";
  if (set) {
    set(step);
    // The card and its ID take the name of what it reads, which changes the key.
    followSource();
  }
  checkpoint();
  redraw();
  emit("added", state.sel!);
  return state.sel!;
}

/** Why the last line was refused. It goes with the next thing the user does. */
let refusal = "";
function forgetRefusal() {
  if (refusal && state.alert === refusal) state.alert = "";
  refusal = "";
}

export function link(a: string, b: string) {
  if (!has("jobs.edit")) return;
  forgetRefusal();
  // What a table takes goes through its check.
  const check = checkBefore(state, a, b), to = check ?? b;
  const problem = linkProblem(state, a, to);
  if (problem) {
    state.alert = refusal = problem;
    return redraw();
  }
  const before = kindText(state.N[to].t)[3] == 1 ? inputsOf(state.E, to)[0] : undefined;
  edit(() => {
    // In its place, so that the other lines keep theirs.
    if (before !== undefined) state.E[state.E.findIndex((e) => e[1] === to)] = [a, to];
    else connect(state, a, to);
    takeOutput(state, a, to);
    // A table which was not set yet takes the way which fits what now comes.
    const table = state.N[to];
    if (table.t === "load" && !table.c[0][1] && table.c[1][1] === "overwrite") table.c[1][1] = table.fitted = modeFor(state, to);
    state.msg = "";
    if (state.S[to] == "need") state.S[to] = "new";
  });
  if (check) emit("removed", fill(t("linkedCheck"), { name: state.N[b].n }));
  else if (before !== undefined) emit("removed", fill(t("linkReplaced"), { before: state.N[before].n, after: state.N[a].n }));
}

/** Remove the chosen line or step. */
export function remove() {
  if (state.busy || !has("jobs.edit")) return;
  const { es, sel } = state;
  let said = t("removedEdit");
  if (es !== null) {
    vacate(state, es);
    state.E.splice(es, 1);
    state.es = null;
    said = t("removedLine");
  } else if (sel) {
    const inputs = inputsOf(state.E, sel), after = state.E.filter((e) => e[0] === sel);
    if (inputs.length === 1 && after.length) {
      // What came in goes on to the next steps, each at the place it had.
      const [from] = inputs;
      const taken = state.E.find((e) => e[1] === sel)?.[2];
      state.E = state.E.flatMap((e): Edge[] =>
        e[1] === sel ? [] : e[0] !== sel ? [e]
          : state.N[e[1]].t === "union" && state.E.some(([a, b]) => a === from && b === e[1]) ? [] : [edge(from, e[1], taken)]);
      said = t("bridged");
    } else {
      for (let i; (i = state.E.findIndex((e) => e[0] === sel)) >= 0; ) {
        vacate(state, i);
        state.E.splice(i, 1);
      }
      state.E = state.E.filter((e) => e[1] !== sel);
    }
    delete state.N[sel];
    delete state.S[sel];
    state.sel = null;
  } else return;
  state.msg = "";
  dropLostInsertions();
  checkpoint();
  redraw();
  emit("removed", said);
}

export function dropLostInsertions() {
  for (const [key, n] of Object.entries(state.N)) {
    if (!n.insert) continue;
    const { a, b, all } = n.insert, joined = (from: string, to: string) => state.E.some((e) => e[0] === from && e[1] === to);
    if (!(all ? state.E.some((e) => e[0] === a && e[1] !== key) : joined(a, b)) || !joined(a, key) || reach(state.E, b, key)) delete n.insert;
  }
}

export function tidy() {
  if (state.busy || !has("jobs.edit")) return;
  state.B2 = positionRows(state.N);
  arrange(state, state.B2);
  checkpoint();
  redraw();
  emit("arranged");
}

/** After the name or a setting of a new source: the card and its ID follow the file or table. */
/** The title of a source, with a number where another source is called so already. */
function freeTitle(title: string, mine: Step) {
  const taken = new Set(Object.values(state.N).filter((o) => o !== mine && bandOf(o.t) === "collect").map((o) => o.n.toLowerCase()));
  let free = title;
  for (let i = 2; taken.has(free.toLowerCase()); i++) free = `${title} ${i}`;
  return free;
}

export function followSource() {
  const n = state.N[state.sel!];
  if (bandOf(n.t) === "collect" && (n.n === kindText(n.t)[1] || n.n === n.autoTitle) && sourceTitle(n)) n.n = n.autoTitle = freeTitle(sourceTitle(n), n);
  if (!n.suggestId || state.E.some(([a]) => a === state.sel)) return;
  const key = freeId(state.N, suggestedId(n), state.sel);
  if (key === state.sel) return;
  state.N[key] = n;
  state.S[key] = state.S[state.sel!];
  delete state.N[state.sel!];
  delete state.S[state.sel!];
  state.sel = key;
  if (n.autoRaw) n.raw = "raw." + key;
}

/** Put these steps in place of the graph, as the old openGraph did: undo, run date and baseline are the caller's. */
export function replaceGraph(steps: Record<string, any>, otherNames: Record<string, string>) {
  const { N, E } = openGraph(steps, otherNames);
  state.N = N;
  state.E = E;
  state.S = Object.create(null);
  state.es = state.pick = null;
  untangle();
  state.sel = Object.keys(N).at(-1) ?? null;
}

// Layouts saved with narrower cards can overlap at the new width. The old page
// looks at the places as written, before the rows move the sources and tables.
function untangle() {
  if (overlaps(state.N)) {
    state.B2 = positionRows(state.N);
    arrange(state, state.B2);
    emit("arranged");
  }
  state.B2 = positionRows(state.N);
}

/** Lays out steps which were put into the graph at once, as the old openGraph did, and fits the view. */
export function placeBuilt() {
  untangle();
  emit("arranged");
}
