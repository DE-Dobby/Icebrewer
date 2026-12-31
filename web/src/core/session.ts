// The job's file, its draft and what is asked of the server: open, save, run,
// preview, rollback, the progress of a run, and leaving. A port of index.html's
// action() and what stands around it; the order of the steps is kept.
import { took } from "./took.ts";
import { has, onMe } from "./can.ts";
import { foldSteps } from "./fold.ts";
import { waitText } from "../ui/range.ts";
import { fill, t } from "./i18n.ts";
import { num } from "./values.ts";
import { sendThrough } from "../api/client.ts";
import { askPython, type Asked } from "./python-ask.ts";
import { changing, editorRead, readData, repeatedKey, request, seeking, silent, stepStale } from "./server.ts";
import { opens,
  emit,
  configuration, dirty, graphKey, renameCode, history, on, redraw, replaceGraph, resetHistory, selectStep, use, serialize, state,
} from "./store.ts";
import {
  applyResults, canResume, rawNote, recovery, rememberOutcome, resumeReason, runText, statusText,
} from "./outcome.ts";
import type { Edge } from "./types.ts";
import type { LineEntry } from "../api/types.ts";
import { frameCheck } from "./checks.ts";
import { proposals } from "./proposals.ts";
import { codeFiles } from "./code-files.ts";
import { forgetResults, keepResults, showResults } from "./ran.ts";
import { draftOnly } from "./draft-only.ts";
import { learnOwners, makesNew } from "./owners.ts";
import { notConnected } from "./loose.ts";
import { openGraph } from "./model.ts";
import { drop, read, write } from "./kept-in-browser.ts";

/** What only the page can do. Set by editor/page.ts. */
export const page = {
  /** Show the first unfinished setting; true when there is one. */
  focusMissing: (): boolean => false,
  /** The same for the run date alone, without which no step can be calculated. */
  focusDate: (): boolean => false,
  /** The date the next request runs for, and the run date dialog's choice. */
  runDateFor: (_op: string): string | null => null,
  shown: (_d: any, _op: string) => {},
  /** The step frame's part of an action; returns what to do after it. */
  acting: (_op: string): (() => void) => () => {},
  /** Keeps the focused field through a save. */
  rememberField: (): (() => void) => () => {},
  dialogOpen: () => !!document.querySelector("dialog[open]"),
  /** Whether a run is still being checked. Set by run.ts. */
  checking: () => false,
  otherNames: () => JSON.parse(document.getElementById("otherNames")!.textContent!) as Record<string, string>,
};

const params = () => new URLSearchParams(location.search);
export function jobFromAddress() {
  const p = params();
  return p.has("file") ? { filename: p.get("file")!, fresh: p.has("new") } : p.get("job");
}
const job = () => state.job as any;
/** The job file as the command line would name it. */
export const jobPath = (): string => job()?.filename || draftPath || "";
const rdRuleOf = (reply: any) => (reply ? { days_ago: reply.days_ago ?? 0, timezone: reply.timezone || "UTC" } : null);

// Keep the base graph in memory. The disk draft contains editable fields only,
// and its revision stays pinned until conflict review succeeds.
let draftPath: string | null = null, draftRef: { id: string; token: string } | null = null, keptGraph: string | null = null;
let draftTimer: ReturnType<typeof setTimeout>, writing: Promise<boolean> | null = null, dropping: Promise<boolean> | null = null;
let draftError = "", draftLocked = false, restored = false, editedSinceRestore = false, draftName = "", draftCode = "";
let initialDraft: any, readRetry: ReturnType<typeof setTimeout>;
/** The name of the first draft of a new job. */
const mint = Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) => b.toString(16).padStart(2, "0")).join("");
/** A draft request got no answer: a draft this page does not know of may be on disk. */
let unanswered = false;
/** A draft on disk which is not what this tab holds: the user has to choose. */
let other: { id: string; token: string } | null = null;
/** The draft of another tab or browser, which stands where this tab's would. */
let theirs: any = null;
/** The draft of another person which this one has said to go on with. */
let over = "";
/** Once: open the file and leave the other's draft where it is. */
let skipDraft = false;
/** The version the user chose to replace, until a Save has done it. */
let replacing: string | null = null;
let pending: any, checking: Promise<boolean> | null = null;
// The YAML this job was read from, kept in case the file goes.
let source: string | null = null, sourceLacks: string[] | null = null;
// A new job: no file yet, so none it can be saved to.
export const file = {
  unwritten: false,
  savedSteps: null as any,
  /** Told once of each version which the server says is on the disk instead. */
  onElsewhere: null as (() => void) | null,
  elsewhere: "",
};
export let leaving = false;
export const setLeaving = (value: boolean) => void (leaving = value);

const currentDraftId = () => new URL(location.href).searchParams.get("draft");
/** Another's draft is changed only where the request says that this was meant. */
const draftPair = () => draftRef && { id: draftRef.id, token: draftRef.token, ...(draftRef.id === over && { over: true }) };
/** Whose a draft is which is not this person's. None without sign-in. */
const person = (record: any): string => (record?.by?.other ? record.by.name : "");

// Tells this tab, and this browser, from others where two work on a job.
const browserId = read("localStorage", "client") || crypto.randomUUID();
write("localStorage", "client", browserId);
const tabId = read("sessionStorage", "tab") || crypto.randomUUID();
write("sessionStorage", "tab", tabId);
const clientId = browserId + "/" + tabId;
/** "in another tab …" for a change which was not made by this page, with a space before it. */
function byWhom(by: { client?: string; outside?: boolean; name?: string }) {
  // Another person, also where both use one browser.
  if (by.name) return " " + fill(t("byPerson"), { name: by.name });
  if (by.outside) return " " + t("byOutside");
  // Its own write, whose answer was lost, was nobody else's.
  if (!by.client || by.client === clientId) return "";
  return " " + t(by.client.startsWith(browserId + "/") ? "byTab" : "byBrowser");
}
const when = (at: string) => new Date(at).toLocaleString(document.documentElement.lang);
const theirsSaid = () => fill(t("draftWho"), { time: when(theirs.saved_at), who: byWhom({ client: theirs.state.client, name: person(theirs) }) });
const draftTaken = (name: string) => (name ? fill(t("draftPerson"), { name }) : t("draftChanged"));
/** What this tab holds while another's draft is kept, so that a reload does not lose it. */
function keepMine() {
  if (draftCode !== "draft_changed" || other || !state.baseline) return;
  if (dirty()) write("sessionStorage", "myEdit", JSON.stringify({ path: draftPath, revision: state.revision, state: draftState() }));
  else drop("sessionStorage", "myEdit");
}
/** This tab no longer stands behind another's draft. */
function release() {
  draftRef = keptGraph = theirs = null;
  draftLocked = restored = false;
  draftCode = draftError = "";
  drop("sessionStorage", "myEdit");
  draftNotice();
}

export function draftNotice() {
  const kept = !!draftRef && keptGraph === graphKey();
  const message = draftError || (restored ? (editedSinceRestore && kept ? t("draftKept") : t("draftRestored")) : "");
  state.draft = { who: draftLocked && theirs ? theirsSaid() : "", take: draftLocked && !!person(theirs), message, error: !!draftError, discard: !!draftRef && !draftLocked, kept: !restored && !draftError && kept ? t("draftKept") : "", stored: kept };
  redraw();
}
function draftFailure(e: any) {
  draftCode = e.error;
  draftLocked = draftCode === "draft_changed";
  draftError = draftLocked ? draftTaken(e.by || "") :
    e.error === "draft_secret" ? t("draftSecret") + " " + [e.step, e.field].filter(Boolean).join(" · ") :
    t("draftUnavailable") + " " + (e.reason || "");
  keepMine();
  draftNotice();
}
async function draftRequest(route: string, body: unknown, exiting = false) {
  const text = JSON.stringify(body);
  const r = await request("draft_" + route, body, { keepalive: exiting && new Blob([text]).size < 64000, signal: AbortSignal.timeout(10000) });
  const data = await readData(r);
  if (!r.ok || data.error) throw data;
  return data;
}
function clearDraft() {
  draftRef = keptGraph = other = theirs = null;
  restored = draftLocked = unanswered = false;
  draftCode = draftError = "";
  drop("sessionStorage", "myEdit");
  clearTimeout(draftTimer);
  if (new URL(location.href).searchParams.has("draft")) {
    const url = new URL(location.href);
    url.searchParams.delete("draft");
    if (job()?.filename) url.searchParams.set("file", job().filename);
    if (job()?.fresh) url.searchParams.set("new", "");
    window.history.replaceState(null, "", url);
  }
  draftNotice();
}
/** Where the cards stood in the file which this page opened. */
function openedCards(): Record<string, [number, number]> | undefined {
  try {
    const steps = JSON.parse(state.baseline!);
    delete steps.$run_date;
    return Object.fromEntries(Object.entries<any>(steps).map(([key, s]) => [key, [s.x, s.y]]));
  } catch {
    return undefined;
  }
}
/** The file and its cards are as they were opened: only what is registered moved. */
const asOpened = (d: any, base: string, cards: Record<string, [number, number]>) =>
  d.source === base && Object.keys(d.steps).length === Object.keys(cards).length &&
  Object.entries<any>(d.steps).every(([key, s]) => cards[key] && (s.x === undefined || (cards[key][0] === s.x && cards[key][1] === s.y)));
/** Goes on from a new registration of the same file, with the edit and its draft. */
async function followRegistration(revision: string): Promise<boolean> {
  const cards = openedCards();
  if (source === null || !cards || !dirty() || job()?.fresh) return false;
  const seen = state.revision, d = await editorRead("open", { job: state.job }).catch(() => null);
  if (state.revision !== seen || d?.revision !== revision || !asOpened(d, source, cards)) return false;
  // Not another's change to what was pressed: a Save or Run goes on.
  outrun = seen;
  state.revision = revision;
  state.changed = null;
  if (draftRef) await flushDraft(false, true);
  redraw();
  return true;
}
/** Whether the draft holds what the file, which writes the same, does not. */
const holdsMore = (found: any, graph = { N: state.N, E: state.E }) =>
  codeFiles.dirty() || !found.opened || draftOnly(graph, openGraph(found.opened, page.otherNames()));
/** Nothing to ask: the file holds all that the draft does. */
const holdsAll = (found: any) => found.same === true && !holdsMore(found);
function draftState() {
  const { N, sel, tab, runDate, savedRunDate } = state;
  return { client: clientId, ...(openedCards() && { cards: openedCards() }), steps: serialize(true), sel, tab, reviewReload: !!state.review, filename: job()?.filename,
    ...(source === null ? {} : { base: source }),
    ...(sourceLacks ? { without: sourceLacks } : {}),
    ...(runDate || savedRunDate ? { run_date: runDate } : {}),
    automatic: Object.entries(N).filter(([, n]) => n.autoRaw || n.suggestId).map(([k, n]) => [k, !!n.autoRaw, !!n.suggestId]),
    pendingInsert: Object.entries(N).filter(([, n]) => n.insert).map(([key, n]) => [key, n.insert]),
    ...(Object.values(N).some((n) => n.tableKind === "new") && { newTables: Object.keys(N).filter((k) => N[k].tableKind === "new") }),
    ...(Object.values(N).some((n) => n.placing) && { placing: Object.entries(N).filter(([, n]) => n.placing).map(([key, n]) => [key, n.placing]) }) };
}
export function unconfirmed() {
  // With nothing edited, a draft which is another's now cannot be removed: it holds nobody here.
  return !!state.baseline && (dirty() ? graphKey() !== keptGraph || draftLocked : !!writing || (!draftLocked && (!!draftRef || unanswered)));
}
function queueDraft() {
  clearTimeout(draftTimer);
  state.draft.kept = "";
  state.draft.stored = false;
  if (restored) {
    editedSinceRestore = true;
    if (!draftError) state.draft.message = t("draftLabel");
  }
  if (!draftLocked) draftTimer = setTimeout(() => flushDraft(), 900);
  keepMine();
  // All of it undone, also after the question was closed: only the one version is left.
  if (other && !dirty()) offerDraft();
}
// A write can be applied and its answer lost, or one sent while the page was
// left can reach the disk after the next page read the draft. The tab notes what
// it sends, so as not to take its own write for another tab's.
const sentAs = (s: any) => {
  const text = JSON.stringify([s.steps, s.run_date ?? null]);
  let hash = 0;
  for (let i = 0; i < text.length; i++) hash = (Math.imul(hash, 31) + text.charCodeAt(i)) | 0;
  return text.length + ":" + hash;
};
const sentDrafts = (): string[] => JSON.parse(read("sessionStorage", "draftSent") || "[]");
/** Writes of edits which were left without saving, of which it is not known
 * whether they reached the disk: such a draft is removed where it turns up. */
const leftDrafts = (): string[] => JSON.parse(read("localStorage", "draftLeft") || "[]");
const forgetLeft = (sent: string) => {
  if (leftDrafts().includes(sent)) write("localStorage", "draftLeft", JSON.stringify(leftDrafts().filter((s) => s !== sent)));
};
async function adoptOwnDraft() {
  // Where the answer to the first write was lost, only the path finds it, and
  // for a new job the name which this page gave it.
  if (!draftRef && !draftPath && !unanswered) return false;
  // Without an answer nothing is known about the other writer: the failure of this
  // read is what is said, and the write is tried again.
  const data = await draftRequest("get", { id: draftRef?.id ?? (draftPath ? null : mint), path: draftPath });
  const record = data.draft;
  // A save or a removal took the draft away, this tab's own or another's: there
  // is nothing to overwrite, so what is here is kept anew.
  if (!record && !data.ignored) {
    draftRef = keptGraph = theirs = null;
    return true;
  }
  if (!record || record.token === draftRef?.token) return false;
  if (person(record) || !sentDrafts().includes(sentAs(record.state))) {
    theirs = record;
    return false;
  }
  draftRef = { id: record.id, token: record.token };
  keptGraph = null;
  return true;
}
// The answer may be lost with the draft already gone: the page no longer counts
// it as kept, and knows that it was this tab which took it away.
async function dropDraft(exiting = false) {
  keptGraph = null;
  await draftRequest("drop", draftPair(), exiting);
}
// Serialize writes, including a clean undo that arrives during a put.
export async function flushDraft(exiting = false, renew = false): Promise<boolean> {
  clearTimeout(draftTimer);
  // Who may no longer change jobs has nowhere to keep one: what was typed stays on the page.
  if (abandoning || !has("jobs.edit")) return false;
  if (writing) return writing;
  if (!state.baseline || draftLocked) return false;
  writing = (async () => {
    // A write which overtook the removal would make it look like another tab's.
    if (dropping && !exiting && !(await dropping) && draftLocked) return false;
    try {
      for (let adopted = false; ; ) {
        const graph = graphKey();
        try {
          if (graph === state.baseline) {
            // All undone, and the write may have arrived without its answer: that draft goes too.
            if (!draftRef && unanswered) await adoptOwnDraft();
            if (draftRef) await dropDraft(exiting);
            clearDraft();
          } else if (graph !== keptGraph || renew) {
            const s = draftState();
            write("sessionStorage", "draftSent", JSON.stringify([...sentDrafts().slice(-3), sentAs(s)]));
            const data = await draftRequest("put", { path: draftPath, id: null, token: null, ...draftPair(), ...(draftPath || draftRef ? {} : { mint }),
              name: draftName, revision: job()?.fresh ? null : state.revision, state: s }, exiting);
            draftRef = data;
            keptGraph = graph;
            // The same edits made again are wanted.
            forgetLeft(sentAs(s));
            if (job()?.fresh) {
              const url = new URL(location.href);
              url.searchParams.set("draft", data.id);
              window.history.replaceState(null, "", url);
            }
          }
        } catch (e: any) {
          if (e.error !== "draft_changed" || adopted || !(await adoptOwnDraft())) throw e;
          adopted = true;
          continue;
        }
        if (graph === graphKey()) break;
      }
      draftCode = draftError = "";
      draftNotice();
      return true;
    } catch (e: any) {
      // What the server says in words is an answer. A lost or a late one is an Error.
      if (e instanceof Error) unanswered = true;
      if (e.name === "TimeoutError" || e.name === "AbortError") late = true;
      draftFailure(e);
      // Also after the write of a page which was hidden or about to be left: it may
      // stay, and on a page which goes the timer goes with it.
      if (!draftLocked && e.error !== "draft_secret") draftTimer = setTimeout(() => flushDraft(), 5000);
      return false;
    }
  })();
  try { return await writing; } finally { writing = null; }
}
async function discardDraft() {
  clearTimeout(draftTimer);
  while (writing) await writing;
  dropping = (async () => {
    try {
      if (draftRef) await dropDraft();
      clearDraft();
      return true;
    } catch (e) { draftFailure(e); return false; }
  })();
  try { return await dropping; } finally { dropping = null; }
}
/** A page which is being left for good writes no draft again. */
let abandoning = false;
/** A write which the server was too slow to answer: it may still reach the disk. */
let late = false;
/** Removes this tab's draft, so that nothing of what was not saved is offered
 * again. False where it may still be there. Another tab's draft, and one which
 * cannot be read, stay as they are. */
export async function abandonDraft(): Promise<boolean> {
  clearTimeout(draftTimer);
  abandoning = true;
  try {
    while (writing) await writing;
    if (draftLocked) return true;
    // The answer to a write was lost: what it left is found first.
    if (!draftRef && unanswered)
      // A server which cannot be reached says nothing of what it took before.
      // Leaving goes on, and what may be there is noted, unless a write was late.
      await adoptOwnDraft().catch((e) => {
        if (late || !(e instanceof TypeError)) throw e;
        write("localStorage", "draftLeft", JSON.stringify([...leftDrafts(), ...sentDrafts()].slice(-8)));
      });
    if (await discardDraft()) return true;
    // Refused as changed, and the change may be this tab's own late write.
    if (draftCode !== "draft_changed" || !(await adoptOwnDraft())) return false;
    draftLocked = false;
    draftCode = draftError = "";
    return await discardDraft();
  } catch (e) {
    draftFailure(e);
    return false;
  } finally {
    abandoning = false;
  }
}
/** The Discard draft button. */
export async function discardRestored() {
  if (state.busy || !confirm(t("draftDiscardQuestion"))) return;
  const fresh = job()?.fresh;
  state.inert = state.unopened = true;
  redraw();
  if (await discardDraft()) {
    leaving = true;
    if (fresh) location.replace("/jobs");
    else location.reload();
  } else {
    state.inert = state.unopened = false;
    redraw();
  }
}
export async function transferDraft() {
  if (unconfirmed() && !(await flushDraft())) return false;
  write("sessionStorage", "editorReturn", JSON.stringify({ url: location.href, sel: state.sel, tab: state.tab, reviewReload: !!state.review }));
  leaving = true;
  return true;
}
export async function openConnections(mode: string) {
  if (!(await transferDraft())) return;
  write("sessionStorage", "connectionReturn", JSON.stringify({ url: location.href }));
  location.assign("/connections?" + mode);
}
export async function switchLanguage(next: string) {
  if (!(await transferDraft())) return;
  document.cookie = `lang=${next}; Path=/; Max-Age=31536000; SameSite=Strict`;
  leaving = true;
  location.reload();
}
/** Leave without the unconfirmed edits. */
export function discardEdits(href: string) {
  clearTimeout(draftTimer);
  leaving = true;
  location.assign(href);
}

function retryDraft() {
  clearTimeout(readRetry);
  readRetry = setTimeout(async () => {
    if (draftCode !== "unreadable") return;
    // Never open a recovered draft over newer edits in this tab.
    const idle = () => !state.busy && !dirty() && !page.dialogOpen() &&
      !document.activeElement?.matches("input,textarea,select") &&
      !(document.activeElement as HTMLElement | null)?.isContentEditable;
    if (!state.baseline) return idle() ? startEditor() : retryDraft();
    // Asked even while the user types: where there is no draft, theirs can be kept.
    const data = await draftRequest("get", { path: draftPath }).catch(() => null);
    if (draftCode !== "unreadable") return;
    // Two versions: the draft on disk, and what was typed while it could not be read.
    if (data?.draft && !data.ignored && !state.busy && dirty()) {
      other = { id: data.draft.id, token: data.draft.token };
      draftCode = "draft_changed";
      draftError = t("draftChanged");
      draftNotice();
      return offerDraft();
    }
    if (data?.ignored) {
      // The answer is about the draft now, not about a lost request.
      draftCode = data.unreadable ? "unreadable" : "";
      draftError = t("draftIgnored");
      draftNotice();
      return data.unreadable ? retryDraft() : undefined;
    }
    if (!data || state.busy || (data.draft && !idle())) return retryDraft();
    if (data.draft) {
      initialDraft = data.draft;
      draftCode = draftError = "";
      draftLocked = false;
      return action("open");
    }
    draftCode = "";
    draftLocked = false;
    draftError = data.aside ? t("draftAside") + " " + data.aside : "";
    draftNotice();
    if (dirty()) flushDraft();
  }, 2000);
}
/** Asks which of the two stays. `now` is for a click, which is not typing. */
async function offerDraft(now = false) {
  clearTimeout(readRetry);
  if (!other) return;
  // Undone: nothing of this tab stands against the draft, which opens as usual.
  if (!dirty()) {
    other = null;
    draftCode = "unreadable";
    draftError = "";
    draftNotice();
    return retryDraft();
  }
  // Not while typing: a key pressed then would press one of the buttons.
  const typing = !!(document.activeElement?.matches("input,textarea,select") ||
    (document.activeElement as HTMLElement | null)?.isContentEditable);
  const current = state.busy || page.dialogOpen() || (!now && typing) ? null : await disk().catch(() => null);
  if (!other) return;
  if (!current?.revision) {
    readRetry = setTimeout(() => offerDraft(now), 1000);
    return;
  }
  pending = current;
  state.conflict = { detail: draftError, loadDisabled: false, draft: false, by: "", differs: null };
  redraw();
}
/** The page of a new job was loaded again before it found the file which a Save
 * with no answer wrote. Returns what to say once the job is open. */
async function findLost(): Promise<string> {
  try {
    const current = await disk();
    // Not there yet: the Save may still be on its way.
    if (!current.saved && !current.suggestion) return askAfterLost(), "";
    const id = currentDraftId();
    const draft = id ? (await draftRequest("get", { id, path: null })).draft : null;
    let said = "";
    if (current.saved) {
      if (draft && !draft.path) {
        // What was typed since that Save goes on as a draft of the file.
        await draftRequest("put", { path: current.draft_path, id: null, token: null, name: draft.name, revision: current.revision, state: draft.state });
        await draftRequest("drop", { id, token: draft.token });
      }
      job().fresh = false;
    } else {
      keepLost(null);
      // Another file has the name. A draft moves to a free one by itself.
      if (draft) return "";
      state.job = { filename: current.suggestion, fresh: true };
      said = t("draftRenamed") + " " + current.suggestion;
    }
    keepLost(null);
    window.history.replaceState(null, "", "/?file=" + encodeURIComponent(job().filename) + (job().fresh ? "&new=" : ""));
    return said;
  } catch {
    // What follows says why the job does not open.
    return "";
  }
}

let openAgain: ReturnType<typeof setTimeout>;
/** An open was lost and is asked again by itself, with its sentence still shown. */
let askingAgain = false;
/** A job which is not on the page after a while is called slow. Nothing is given
 * up: a large job may take longer, and it opens when its answer comes. */
let slowOpen: ReturnType<typeof setTimeout>;
function watchOpen(on: boolean) {
  clearTimeout(slowOpen);
  if (state.openSlow) {
    state.openSlow = false;
    redraw();
  }
  if (on) slowOpen = setTimeout(() => { state.openSlow = true; redraw(); }, 4000);
}
export async function startEditor() {
  if (!state.baseline) watchOpen(true);
  clearTimeout(readRetry);
  clearTimeout(openAgain);
  let said = "";
  const kept = JSON.parse(read("sessionStorage", "lostSave") || "null");
  if (job()?.fresh && kept?.filename === job().filename) {
    lost = kept;
    said = await findLost();
  }
  const draftId = has("jobs.edit") ? currentDraftId() : null;
  if (draftId) {
    try {
      const data = await draftRequest("get", { id: draftId, path: null });
      initialDraft = data.draft;
      if (!initialDraft) throw data;
      draftCode = "";
      const { path, state: kept, name } = initialDraft;
      if (path && /^[^/]+\.ya?ml$/i.test(path)) state.job = { filename: path };
      else {
        const suggestion = await editorRead("suggest", { name: kept.filename || name });
        if (!suggestion.filename) throw suggestion;
        state.job = { filename: suggestion.filename, fresh: true };
      }
    } catch (e: any) {
      // Also a lost request is asked again: the draft is still there.
      if (e.unreadable || e instanceof Error) { draftCode = "unreadable"; retryDraft(); }
      state.alert = e.aside ? t("draftAside") + " " + e.aside : t("draftIgnored");
      watchOpen(false);
      redraw();
      return;
    }
  }
  await action("open");
  if (said) {
    state.alert = said;
    redraw();
  }
}
async function restoreDraft(d: any) {
  draftName = d.file;
  draftPath = job()?.fresh ? null : d.draft_path;
  if (!initialDraft && (draftRef || draftError)) {
    draftRef = keptGraph = other = null;
    restored = draftLocked = unanswered = false;
    draftError = draftCode = "";
    draftNotice();
  }
  const transfer = JSON.parse(read("sessionStorage", "editorReturn") || "null");
  const view = transfer?.url === location.href ? transfer : null;
  if (view) {
    drop("sessionStorage", "editorReturn");
    drop("sessionStorage", "connectionReturn");
  }
  if (skipDraft || !has("jobs.edit")) {
    skipDraft = false;
    return view;
  }
  const mineKept = JSON.parse(read("sessionStorage", "myEdit") || "null");
  const held = mineKept && draftPath && mineKept.path === draftPath ? mineKept : null;
  try {
    const data = initialDraft ? { draft: initialDraft } : draftPath ? await draftRequest("get", { id: null, path: draftPath }) : {};
    initialDraft = null;
    if (data.ignored) throw data;
    if (data.aside) {
      draftError = t("draftAside") + " " + data.aside;
      draftNotice();
    }
    let record = data.draft;
    if (record?.state && leftDrafts().includes(sentAs(record.state))) {
      await draftRequest("drop", { id: record.id, token: record.token });
      forgetLeft(sentAs(record.state));
      record = null;
    }
    // Loaded again while another's draft was kept: this tab's edit comes back, beside theirs.
    if (held && (!record || sentAs(record.state) !== sentAs(held.state))) {
      restored = true;
      editedSinceRestore = false;
      if (record) {
        theirs = record;
        draftLocked = true;
        draftCode = "draft_changed";
        draftError = draftTaken(person(record));
        draftNotice();
      }
      return { ...held.state, ...view, revision: held.revision, unkept: !record };
    }
    if (held) drop("sessionStorage", "myEdit");
    // Another person's draft is not opened unasked: opened, the next edit would replace it.
    if (person(record) && record.id !== over) {
      theirs = record;
      draftLocked = true;
      draftCode = "draft_changed";
      draftError = draftTaken(person(record));
      draftNotice();
      return view;
    }
    if (record) {
      if (!record.state?.steps || Array.isArray(record.state.steps) || typeof record.state.steps !== "object") throw { ignored: true };
      draftRef = { id: record.id, token: record.token };
      draftPath = record.path;
      editedSinceRestore = false;
      restored = true;
      // A suggested filename is not a file version. A fresh save uses exclusive create.
      return { ...record.state, ...view, revision: job()?.fresh && record.path == null ? d.revision : record.revision };
    }
  } catch (e: any) {
    if (e.ignored) {
      draftLocked = true;
      draftError = t("draftIgnored");
      if (e.unreadable) { draftCode = "unreadable"; retryDraft(); }
    } else {
      // There may be a draft nobody has seen: nothing is written over it until it is read.
      draftFailure(e);
      draftLocked = true;
      draftCode = "unreadable";
      retryDraft();
    }
    draftNotice();
  }
  return view;
}

// ---- the file on disk ----
const disk = async (known = state.revision) => readData(await request("revision", { job: state.job, revision: known, ...(lost && job()?.fresh ? { sent: lost.sent } : {}) }));

function showTargets() {
  const modes: Record<string, string> = { append: t("append"), create: t("create"), overwrite: t("overwrite"), upsert: t("upsert"), replace_date: t("rdReplace"), replace_from: t("tbFrom") };
  const targets: [string, string][] = [];
  for (const [k, s] of Object.entries(serialize())) {
    if (s.save_raw) targets.push([s.save_raw, modes[s.only_new ? "append" : "overwrite"]]);
    if (s.type === "load") targets.push([s.table || t("chooseTable"), loadWords(state.N[k])]);
  }
  state.review = { destinations: targets.map(([name, words]) => name + " (" + words + ")").join(" · ") };
}
export function loadWords(n: (typeof state.N)[string]) {
  const mode = n.c[1][1];
  if (mode === "upsert") {
    const by = n.byGroup, column = by ? n.c[3][1] : n.c[2][1];
    return (by ? t("tbByGroup") : t("tbByKey")) + (column ? " · " + column : "");
  }
  if (mode === "replace_from") return t("colReplaceMode", { column: n.replaceColumn ?? "" }).trim();
  if (mode === "replace_date") return t("rdReplaceCard") + (n.dateColumn ? " · " + n.dateColumn : "");
  return ({ append: t("tbAppendOnly"), overwrite: t("tbOverwrite"), create: t("tbCreate") } as Record<string, string>)[mode] || mode;
}
export function reviewed() {
  state.review = null;
  redraw();
}

/** Asks which version stays. `draft`: the other one is another tab's unsaved edit. */
export function conflict(current: any, error = "", draft = false) {
  if (!draft && job()?.fresh && !draftPath) {
    state.alert = t("jobTaken");
    redraw();
    return;
  }
  pending = current;
  const lacks = current.missing && sourceLacks?.length
    ? " " + t("fileGoneLacks").replace("{parts}", () => sourceLacks!.map((k) => (k === "comments" ? t("fileGoneComments") : k)).join(", "))
    : "";
  state.changed = null;
  state.conflict = {
    detail: error || (current.missing ? t("fileGone") + lacks : ""),
    loadDisabled: !draft && (!!job()?.fresh || !!current.missing),
    draft, by: draft && theirs ? theirsSaid() : "", differs: null,
  };
  void describe(state.conflict, current);
  redraw();
}
/** How what this page would write differs from the disk, or from another's draft. */
function compareWith(revision: string, other?: any, mine: any = { steps: serialize() }): Promise<any> {
  return editorRead("differs", {
    job: state.job, revision, ...(source === null ? {} : { base: source }), ...mine,
    ...(other ? { theirs: { steps: other.steps, ...(other.run_date ? { run_date: other.run_date } : {}) } } : {}),
  }).catch(() => ({ error: t("actionError") }));
}
/** The disk holds what this page would write: there is nothing to ask, and the page takes it. */
async function takeSame() {
  const { sel, tab } = state;
  // Another's draft stays where it is.
  if (draftLocked && theirs) {
    release();
    skipDraft = true;
  } else if (!(await discardDraft())) return false;
  tookOwn = true;
  state.changed = state.conflict = null;
  await action("open");
  if (sel && state.N[sel]) Object.assign(state, { sel, tab });
  state.notice = t("sameSaved");
  redraw();
  return true;
}
/** Fills in who made the other version and how this tab's differs from it. */
async function describe(asked: NonNullable<typeof state.conflict>, current: any) {
  const [now, differs] = await Promise.all([
    asked.draft || current.by ? current : disk().catch(() => null),
    compareWith(current.revision, asked.draft ? theirs?.state : undefined),
  ]);
  if (state.conflict !== asked) return;
  const noSteps = !["added", "removed", "changed", "job"].some((k) => differs[k]?.length);
  if (!asked.draft && noSteps && holdsMore(differs)) differs.only = [...(differs.only ?? []), "draft"];
  if (!asked.draft && holdsAll(differs) && !current.missing && !state.busy) {
    state.conflict = null;
    redraw();
    await takeSame();
    return;
  }
  if (!asked.draft && now?.by && !current.missing && now.revision === current.revision)
    asked.by = fill(t("changedBy"), { time: when(now.by.at), who: byWhom(now.by) });
  asked.differs = differs;
  redraw();
}
export async function loadFile() {
  // The other version is the draft, which opening the job restores.
  if (other || state.conflict?.draft) {
    if (!other) {
      // A new job's draft is found by its ID alone.
      const record = theirs;
      // Asked for: it opens here also where it is another person's.
      over = record?.id ?? "";
      release();
      if (!draftPath) initialDraft = record;
    }
    state.conflict = null;
    redraw();
    // This tab stands where its person left it, not where the other one did.
    const had = state.sel;
    await action("open");
    state.sel = had !== null && had in state.N ? had : null;
    redraw();
    return;
  }
  if (job()?.fresh) return;
  // Another's draft is not this tab's to discard.
  if (draftLocked && theirs) {
    release();
    skipDraft = true;
  } else if (!(await discardDraft())) return;
  state.conflict = null;
  redraw();
  action("open", { refresh: true });
}
/** The person says to go on with another's draft. */
export async function takeOver() {
  // With edits of its own on the page, it is the question which of the two stays.
  if (dirty()) return conflict(await disk(), "", true);
  const record = theirs;
  over = record.id;
  release();
  if (!draftPath) initialDraft = record;
  await action("open");
}
export async function keepEdits() {
  state.conflict = null;
  redraw();
  if (other) {
    over = other.id;
    // Mine takes the other's place as the draft, and is saved from there.
    draftRef = other;
    other = keptGraph = null;
    draftLocked = false;
    draftCode = draftError = "";
    if (!(await flushDraft())) return;
  }
  // The page stands on the other version from here on, also where the Save is
  // refused for an unfinished step: values and checks are read, and a later Save replaces it.
  replacing = state.revision = pending.revision;
  state.baseline = "changed";
  stepStale();
  if (draftRef) await flushDraft(false, true);
  action("save", { steps: serialize() });
}

/** The name offered for "Save as another job". */
export async function copyName(): Promise<string> {
  const stem = jobPath().replace(/^.*\//, "").replace(/\.ya?ml$/i, "");
  const d = await editorRead("suggest", { name: (stem || "job") + "_copy.yaml" }).catch(() => null);
  return d?.filename || "";
}
/** Saves this tab's version as a new job and leaves the other one as it is.
 * Returns why it could not. */
export async function saveAs(filename: string): Promise<string> {
  const name = /\.ya?ml$/i.test(filename) ? filename : filename + ".yaml";
  const next = { filename: name, fresh: true };
  const info = await editorRead("revision", { job: next }).catch(() => ({ error: t("actionError") }));
  if (!info.revision || !info.missing) return info.error || t("jobTaken");
  const steps = serialize(), base = source;
  const before = { job: state.job, revision: state.revision, draftPath, draftRef, draftLocked, draftCode, draftError, theirs };
  state.conflict = null;
  state.job = next;
  state.revision = info.revision;
  draftPath = draftRef = theirs = null;
  draftLocked = false;
  draftCode = draftError = "";
  await action("save", { steps, replace: true, ...(base === null ? {} : { base }) });
  if (job() !== next || job().fresh) {
    state.job = before.job;
    ({ revision: state.revision, draftPath, draftRef, draftLocked, draftCode, draftError, theirs } = before);
    draftNotice();
    return "";
  }
  // This tab's own draft of the first job went into the new one. Another's stays.
  if (before.draftRef && !before.draftLocked) await draftRequest("drop", before.draftRef).catch(() => {});
  state.historyJob = "";
  await action("open");
  return "";
}

/** The file which is on disk now is not the one shown: said before anything is pressed. */
async function noteChange(changed: any, seen: typeof state.revision) {
  const away = () => seen !== state.revision || state.busy || state.apart || state.after || state.liveRun || state.conflict || page.dialogOpen() || job()?.fresh || lost || checking;
  if (away()) return;
  // The file may hold just what was typed here, as after a Save whose answer was lost.
  if (changed && !changed.missing && dirty() && (await followRegistration(changed.revision))) return;
  if (changed && !changed.missing && dirty() && holdsAll(await compareWith(changed.revision))) {
    const typing = document.activeElement?.matches("input,textarea,select") ||
      (document.activeElement as HTMLElement | null)?.isContentEditable;
    if (!typing && !away()) await refresh();
    return;
  }
  if (away()) return;
  const said = changed ? fill(t("changedBanner"), { time: when(changed.at), who: byWhom(changed) }) : "";
  if ((state.changed || "") === said) return;
  state.changed = said || null;
  redraw();
}

// A Save or Run of a new job which got no answer: what it sent, to tell the file
// it wrote from another one of that name. The tab keeps it over a reload.
let lost: { filename: string; sent: unknown; graph: string } | null = null;
function keepLost(value: typeof lost) {
  lost = value;
  if (value) write("sessionStorage", "lostSave", JSON.stringify(value));
  else drop("sessionStorage", "lostSave");
}
let tookOwn = false, probe: ReturnType<typeof setTimeout>;
/** Asks until the server answers, so that the page does not stay a new job's. */
function askAfterLost() {
  clearTimeout(probe);
  probe = setTimeout(async () => {
    if (!lost || !job()?.fresh) return;
    const answered = !state.busy && !page.dialogOpen() && (await disk().catch(() => null));
    if (!answered) return askAfterLost();
    if (answered.saved) refresh();
  }, 2000);
}
/** The file which is there is the one this page wrote: it is this job's from now on. */
async function takeOwn(current: any) {
  const { graph } = lost!;
  keepLost(null);
  tookOwn = true;
  job().fresh = false;
  // What was typed since that Save is in a draft of the new job, which goes: from
  // here on the draft is the file's.
  await writing;
  if (draftRef && !draftPath) await dropDraft().catch(() => {});
  window.history.replaceState(null, "", "/?file=" + encodeURIComponent(job().filename));
  draftPath = current.draft_path;
  file.unwritten = false;
  // The draft went with the file.
  clearDraft();
  state.alert = state.msg = "";
  state.baseline = graph;
  state.revision = current.revision;
  emit("saved");
  // With nothing edited since, the page shows the job as the file holds it.
  if (graphKey() === graph) await action("open");
  else {
    queueDraft();
    redraw();
  }
}

let recheck = false;
/** The version which a run of this page registered since: the file is the same. */
let outrun: string | null = null;
/** Whether a button waits for a read it cannot go on without. */
let clicked = false;
export function waitedFor(on: boolean) {
  clicked = on;
}
/** ``asked``: the user pressed for it, so an open dialog is theirs and no reason to wait. */
export function refresh(focused = false, asked = false): Promise<boolean> | boolean {
  // A post-run check may have read the file before focus returned. A button
  // activated by this focus event must await both reads.
  if (checking) {
    if (focused) recheck = true;
    return checking;
  }
  if (state.busy || !state.revision || (!asked && page.dialogOpen())) return false;
  // The file is the one which this page has just handed to its run.
  if (state.apart) return true;
  checking = (async () => {
    do {
      recheck = false;
      if (!(await checkRevision())) return false;
    } while (recheck);
    return true;
  })().finally(() => { checking = null; });
  return checking;
}
async function checkRevision() {
  try {
    const current = await disk();
    if (current.saved && lost) {
      await takeOwn(current);
      return true;
    }
    if (job()?.fresh && current.suggestion) {
      const next = { filename: current.suggestion, fresh: true };
      const info = await editorRead("revision", { job: next });
      if (!info.revision || !info.missing) throw Error(t("jobTaken"));
      state.job = next;
      state.revision = info.revision;
      draftName = next.filename;
      state.title = next.filename;
      state.alert = t("draftRenamed") + " " + next.filename;
      redraw();
      return false;
    }
    if (current.error || !current.revision) throw Error(current.error || t("actionError"));
    if (current.revision === state.revision) return true;
    // The file is as this page has it, edited since or not.
    if (current.own_run) {
      outrun = state.revision;
      state.revision = current.revision;
      if (draftRef) await flushDraft(false, true);
      return true;
    }
    if (!current.missing && (await followRegistration(current.revision))) return true;
    if (current.missing || state.baseline !== graphKey()) {
      if (!current.missing && holdsAll(await compareWith(current.revision))) return takeSame();
      conflict(current);
      return false;
    }
    await action("open", { refresh: true });
    if (state.conflict) return false;
    if (state.revision !== current.revision) throw Error(t("fileChanged"));
    return true;
  } catch (e: any) {
    state.alert = e.message || t("actionError");
    redraw();
    return false;
  }
}

// ---- the progress of a run ----
/** The run this page waits for: its ID, and what to do once it has the file. */
let mine: { id: string; accept: (d: any) => void; graph: string | null; steps?: string } | null = null;
/** The request of a run was lost, and the run itself goes on. */
let unheard = false;
/** The place of this job in the line: its run before one which waits. */
export function ownEntry(): LineEntry | undefined {
  const { line, lineJob } = state;
  if (!line || lineJob === null) return undefined;
  return line.running.find((e) => e.job === lineJob) || line.waiting.find((e) => e.job === lineJob);
}
/** Whether this job runs or waits, so that it can neither start again nor be saved. */
export const taken = () => state.apart || state.after || !!state.liveRun || !!ownEntry();
/** Why this job cannot be saved now. */
export const busySave = () => t(state.after ? "lineAfterSave" : "lineBusySave");
/** Watch the run, or edit while it goes on. */
export function edit(on: boolean) {
  state.editing = on;
  if (on) state.liveRun = null;
  lastProgress = null;
  redraw();
  scheduleProgress(0);
}
/** Why First, Cancel or Stop did not happen. It stays while the run goes on. */
let unmoved = "";
/** A Stop of this run was taken, so its end is said as the answer to it. */
let stopAsked = false;
const stopSaid = (cancelled: boolean) =>
  !stopAsked ? (cancelled ? t("lineCancelled") : "") : t(cancelled ? "lineStoppedEarly" : "lineFinished");
/** Whether a run which was stopped had loaded no table yet, raw ones included. */
const nothingLoaded = (d: any) => !d.downstream_failed
  && !Object.values(d.results || {}).some((r: any) => r.committed != null || r.raw_status === "rawSaved");
export async function moveInLine(op: string, id: string) {
  // What was asked for is lost with it, so the sentence stays.
  clicked = true;
  if (op === "cancel" || op === "stop") {
    state.leaving = id;
    redraw();
  }
  try {
    const d = await readData(await request("line", { op, id }));
    if (d.error) {
      state.alert = d.error;
      state.leaving = "";
    }
    else if (state.alert === unmoved) state.alert = "";
    unmoved = d.error || "";
    if (!d.error && op === "stop") stopAsked = true;
    if (d.line) state.line = d.line;
  } catch (e: any) {
    state.alert = unmoved = e.message || t("actionError");
    state.leaving = "";
  }
  clicked = false;
  redraw();
  scheduleProgress(0);
}
let pollTimer: ReturnType<typeof setTimeout>, pollRequest: AbortController | null = null, lastProgress: string | null = null;
let liveGraph: string | null = null;
// The settings give way to a run in another tab, which drops the focus in them.
let returnFocus: (() => void) | null = null;

export function scheduleProgress(delay: number) {
  clearTimeout(pollTimer);
  pollRequest?.abort();
  // Where nothing was opened there is no job to follow, and its last run would take the reason away.
  if (state.revision && !document.hidden && (!state.busy || state.localRun)) pollTimer = setTimeout(pollProgress, delay);
}
async function pollProgress() {
  const poll = (pollRequest = new AbortController());
  const steps = serialize(), graph = graphKey();
  const post = async (path: string, body: unknown) => {
    const response = await request(path, body, { signal: poll.signal });
    if (!response.ok) throw Error(String(response.status));
    return readData(response);
  };
  try {
    const seen = state.revision;
    const { run, same_version, followed, line, job: name, accepted, after, changed } = await post("progress",
      { job: state.job, steps, run_date: state.runDate, seen, ...(mine ? { run_id: mine.id } : {}) });
    if (poll.signal.aborted) return;
    if (changed && changed.revision !== file.elsewhere) {
      file.elsewhere = changed.revision;
      file.onElsewhere?.();
    }
    if (!mine) void noteChange(changed, seen);
    if (line && JSON.stringify([line, name]) !== JSON.stringify([state.line, state.lineJob])) {
      state.line = line;
      state.lineJob = name;
      redraw();
    }
    // Of a run this page did not start itself: it was left while the run went on.
    if (!mine && !state.localRun && !!after !== state.after) {
      state.after = !!after;
      redraw();
    }
    if (accepted && mine && !state.apart) {
      mine.accept(accepted);
      return;
    }
    if (graph !== graphKey() || run === undefined) return;
    foldSteps(state.N, run?.steps);
    const listed = run?.steps ? Object.keys(run.steps).length : 0;
    if (listed && (state.counted?.run !== run.run_id || state.counted!.steps !== listed)) {
      state.counted = { run: run.run_id, steps: listed };
      redraw();
    }
    const entry = ownEntry();
    if (entry && unheard && !state.busy) {
      unheard = false;
      state.msg = state.alert = state.alertTitle = "";
      redraw();
    }
    // While it waits, the page is as free as before. A run which waits to be
    // tried again keeps its panel: the countdown and the stop are there.
    if (entry?.where && !(run?.status === "running" && run.retry) && (state.apart || state.following)) {
      state.following = false;
      if (state.alert === t("jobRunning")) state.alert = "";
      state.liveRun = null;
      state.msg = entry.where;
      redraw();
      return;
    }
    // Its turn has come, and its process is about to report the first step.
    if (entry && state.apart && !state.liveRun && state.msg !== t("running")) {
      state.msg = t("running");
      redraw();
    }
    // Edits, or a window over the page, are not taken away by a run which starts.
    if (state.apart && !state.liveRun && run?.status === "running" && (graph !== mine?.graph || page.dialogOpen())) state.editing = true;
    const wait = run?.status === "running" && run.retry ? waitText(run.retry) : "";
    const key = JSON.stringify([run, same_version, graph, wait, state.editing], (name, value) =>
      name === "duration" && typeof value === "number" ? Math.floor(value) : value);
    // While the other run stands in one step, every answer is like the last one:
    // what emptied the sentence in between would otherwise leave it empty.
    if (state.following && !state.alert && run?.status === "running") {
      state.alert = t("jobRunning");
      redraw();
    }
    if (lastProgress === key) return;
    if (run?.status === "running") {
      state.notice = "";
      if (state.editing) {
        state.msg = t("running");
        redraw();
        lastProgress = key;
        return;
      }
      if (!state.liveRun) returnFocus = page.rememberField();
      state.liveRun = run;
      liveGraph = same_version ? graph : null;
      state.liveMatched = !!same_version;
      if (state.following) state.alert = t("jobRunning");
      else if (state.alert !== unmoved) state.alert = "";
      // How long is left is said beside the button which stops it.
      state.msg = run.retry ? t("rtState")
        : [t("running"), num(run.completed) + "/" + num(run.total), took(Math.floor(run.duration || 0))].join(" · ");
      redraw();
    } else if (state.apart && run?.run_id === mine?.id && run?.status === "success" && followed && !entry && !state.after) {
      // Only the jobs after it are still to end. This one is loaded.
      state.after = true;
      if (!state.editing) state.tab = "main";
      state.editing = false;
      state.liveRun = null;
      state.msg = t("success");
      redraw();
    } else if (!state.localRun && !state.apart) {
      state.editing = false;
      // A CLI run can start and finish entirely between two polls.
      const runs = state.runs;
      const changed = run && (runs[0]?.run_id !== run.run_id || runs[0]?.started !== run.started || runs[0]?.status !== run.status);
      if (changed && !same_version) {
        clearResults();
        state.outcome = recovery.view = state.lastFailure = null;
        state.notice = t("earlierCounts");
        state.runs = [run, ...runs.filter((item: any) => item.run_id !== run.run_id)];
        redraw();
      }
      if (changed && same_version) {
        const d = await post("open", { job: state.job });
        if (poll.signal.aborted || graph !== graphKey() || d.runs?.[0]?.run_id !== run.run_id || d.runs[0].status !== run.status) return;
        state.runs = d.runs;
        state.notice = "";
        applyResults(d, "open", true);
        keepResults(graphKey());
        state.alert = "";
        state.msg = run.status === "success" ? t("success") : runText(run);
      }
      if (state.following || state.liveRun || (changed && same_version)) {
        if (state.following && state.alert === t("jobRunning")) state.alert = "";
        if (state.following && !state.liveRun && !changed) state.msg = "";
        state.following = false;
        if (state.liveRun && !same_version) state.msg = run ? runText(run) : "";
        state.liveRun = null;
        redraw();
        returnFocus?.();
        returnFocus = null;
      }
    }
    lastProgress = key;
  } catch {
    // Transient polling errors must not replace the run's own error.
  } finally {
    if (!poll.signal.aborted) {
      pollRequest = null;
      const near = state.liveRun || state.localRun || state.apart || state.after || state.line?.running.length || state.line?.waiting.length;
      scheduleProgress(mine && !state.apart ? 100 : near ? 1000 : 3000);
    }
  }
}

/** Every edit takes the results off the cards. */
export function clearResults() {
  state.written = new Set();
  state.receipt = null;
  state.msg = state.alert = "";
  state.S = Object.create(null);
  for (const n of Object.values(state.N)) {
    if (n.error) n.previousError = n.error;
    for (const key of ["record", "v", "r", "h", "error", "sn", "cur"]) delete n[key];
  }
  state.notice = "";
}

// ---- actions ----
// "publish: …" or "serve.checked: …" means nothing to a reader: name the step as its card does.
export function namedStep(error: string): { key?: string; error: string } {
  const at = /^(?:serve\.)?([^:\s]+): /.exec(error);
  if (!at || !state.N[at[1]]) return { error };
  // A check's message already says which kind of step it is.
  const name = state.N[at[1]].t === "chk" ? "" : state.N[at[1]].n + ": ";
  return { key: at[1], error: name + error.slice(at[0].length) };
}

/** The file is written: the page holds what it says, under the names it has there. */
function takeFile(d: any) {
  if (job()?.fresh || (currentDraftId() && job()?.filename)) {
    job().fresh = false;
    window.history.replaceState(null, "", "/?file=" + encodeURIComponent(job().filename));
  }
  state.revision = d.revision;
  draftPath = d.draft_path;
  state.runDate = state.savedRunDate = rdRuleOf(d.run_date);
  const selected = d.remap?.[state.sel!] ?? state.sel;
  replaceGraph(d.steps, page.otherNames());
  state.sel = selected && state.N[selected] ? selected : null;
  state.baseline = graphKey();
  emit("saved");
}
const failedText = () => (state.runs[0]?.stopped ? t("runStopped") : state.runs[0]?.status === "partial" ? t("partialRun") : state.runs[0]?.status === "held" ? t("held") : t("failed"));
const laterFailure = (d: any) =>
  [t(d.downstream_stopped ? "downstreamStopped" : "downstreamFailed"),
    d.downstream_resumable ? t("downstreamResume") : t(d.downstream_stopped ? "downstreamRun" : "downstreamFix")].join(" ")
    .replaceAll("{job}", () => d.downstream_failed)
    .replace("{error}", () => d.error.replace(/\.?$/, "."));
function refuseResume(reason: string, id: string) {
  // Never bind a refused retry to a newer run returned by history.
  const refused = { available: false, reason };
  if (state.outcome && state.outcome.run_id === id) {
    state.outcome.resume = refused;
    state.alert = "";
  } else {
    state.outcome = null;
    state.alert = resumeReason(refused);
  }
}
/** The answer to a run which took longer than one request may stay open. */
async function finished(id: string) {
  for (;;) {
    await new Promise((next) => setTimeout(next, 1000));
    try {
      const d = await readData(await request("ran", { run_id: id }));
      if (!d.pending) return d;
    } catch (e: any) {
      // The server may answer again. A page which is left asks no more.
      if (leaving) throw e;
    }
  }
}

/** A request of the user: open, save, run or rollback. */
/** A run which left a table without rows says so beside its success. */
const emptiedNotes = (d: any): string[] => Object.values<any>(d.results ?? {}).flatMap((x) => (x.account?.warnings ?? [])
  .filter((w: any) => w.kind === "emptied")
  .map((w: any) => fill(t("runSaidEmptied"), { table: w.table, count: fill(t("rowsCount"), { count: num(w.rows) }) })));

export const asideText = ({ key, check }: { key: string; check: boolean }) =>
  fill(t(check ? "checkAside" : "stepAside"), { name: state.N[key].n });

/** Asks about each table which a step is to make, before anything is written.
 * One which this job has written itself is its own, and no longer new.
 * Answers a table which could not be asked about. */
export async function checkNewTables(): Promise<string | undefined> {
  let unasked: string | undefined;
  await Promise.all(Object.values(state.N).filter(makesNew).map(async (n) => {
    const table = n.c[0][1];
    const found = await editorRead("owners", { table, job: state.job }).catch(() => null);
    if (!found || found.error) return void (unasked = table);
    learnOwners(table, found);
    if (found.mine) n.tableKind = undefined;
  }));
  redraw();
  return unasked;
}

export async function action(op: string, payload: any = {}) {
  if (["save", "run"].includes(op) && !state.busy && Object.values(state.N).some(makesNew)) {
    const unasked = await checkNewTables();
    // A save writes no table. A run of a "new" table which may be another's does.
    if (unasked && op === "run") {
      state.alert = fill(t("newTableUnasked"), { table: unasked });
      return redraw();
    }
  }
  // A run or a save writes into what it was given, so a second try takes its own.
  const again = { ...payload };
  const after = page.acting(op);
  let over = false;
  const settle = () => { if (!over) { over = true; after(); } };
  let asked: Asked | undefined;
  try { asked = await perform(op, payload, settle); }
  finally { settle(); }
  // Python was off: asked once nothing is under way, and then pressed again.
  if (!asked) return;
  try {
    if (await askPython(asked)) await action(op, { ...again, asked: true });
  } catch (e) {
    state.alert = (e as Error).message;
    redraw();
  }
}
async function perform(op: string, payload: any, settle: () => void): Promise<Asked | undefined> {
  let restore = op === "save" ? page.rememberField() : null;
  if (!state.busy && ["save", "run"].includes(op)) {
    const unfinished = Object.keys(state.N).find((k) => state.N[k].insert);
    if (unfinished) {
      selectStep(unfinished);
      use();
      // A value to correct is said first, as for a step which is in place.
      const { bad, missing } = frameCheck(unfinished);
      state.alert = bad?.message || missing.find((f) => f.message)?.message || t("finishInsert");
      redraw();
      return;
    }
    if (page.focusMissing()) return;
    const [aside] = notConnected(state, state.baseline);
    if (aside) {
      selectStep(aside.key);
      use();
      state.alert = asideText(aside);
      redraw();
      return;
    }
  }
  if (["save", "run", "rollback"].includes(op) && (state.apart || state.after || (op === "run" && ownEntry()))) {
    state.alert = op === "save" ? busySave() : t("jobRunning");
    redraw();
    return;
  }
  if (op === "save" && (replacing === state.revision || (file.unwritten && !job()?.fresh))) {
    Object.assign(payload, { replace: true, ...(source === null ? {} : { base: source }) });
  }
  if (op !== "open" && !payload.replace) {
    const requested = state.revision;
    // The read of the revision is part of what was asked: if it is lost, the sentence stays.
    clicked = true;
    tookOwn = false;
    // The restore question of the change history has a Save button.
    const current = await refresh(false, op === "save");
    clicked = false;
    if (!current) {
      // The question about two versions says it all.
      if (!state.conflict && (op === "save" || !page.dialogOpen())) state.alert ||= state.busy ? t("actionBusy") : t("actionError");
      redraw();
      return;
    }
    // Not another's change: this page has just found that its own Save arrived.
    if (state.revision !== requested && outrun !== requested && !tookOwn) {
      state.alert ||= t("fileChanged");
      redraw();
      return;
    }
    if (state.review && (op === "run" || op === "rollback")) {
      page.shown(null, "review");
      return;
    }
    if (op === "run" && state.rawConflict) return;
    if (payload.resume && (!canResume() || payload.run_id !== state.outcome?.run_id)) {
      state.alert = t("resumeEdited");
      redraw();
      return;
    }
    if (payload.steps) payload.steps = serialize();
    payload.unchanged = state.baseline === graphKey();
  }
  payload.revision ??= state.revision;
  payload.job = state.job;
  if (op === "save" || op === "run") payload.client = clientId;
  if (payload.steps) {
    payload.run_date = state.runDate;
    // A resumed run keeps the date it was started with.
    const date = payload.resume ? null : page.runDateFor(op);
    if (date) payload.date = date;
  }
  if (op === "run") {
    payload.detach = true;
    // Once it was answered, the run says itself what it may not do.
    if (!payload.asked) payload.ask_python = true;
    delete payload.asked;
  }
  if (op === "run" && !payload.resume) payload.run_id = crypto.randomUUID().replaceAll("-", "");
  if (state.busy) {
    state.alert = t("actionBusy");
    redraw();
    return;
  }
  state.busy = true;
  unheard = false;
  state.localRun = op === "run";
  if (state.localRun) {
    stopAsked = false;
    state.runBefore = String(state.runs[0]?.run_id) + " " + state.runs[0]?.started;
  }
  if (state.localRun) { state.written = new Set(); state.receipt = null; }
  lastProgress = null;
  // Give the run request time to register before the first progress read.
  scheduleProgress(state.localRun ? 100 : 0);
  state.pick = null;
  if (!(op === "open" && askingAgain)) state.alert = state.alertTitle = "";
  // Only a run takes the header: what it last said stays through a save.
  if (op === "run") state.msg = t("running");
  state.inert = true;
  if (state.localRun) {
    state.notice = "";
    // Where others are ahead it will wait, and a waiting job shows no steps.
    const waits = !!state.line && (state.line.waiting.length > 0 || state.line.running.length >= state.line.jobs);
    state.liveRun = waits ? null : { starting: true, steps: {} };
    state.liveMatched = state.editing = false;
  }
  redraw();
  let answered: any = null, again = false, edited = false, wroteCode = false;
  const sentGraph = graphKey();
  if (op === "run") mine = {
    id: payload.run_id, graph: null,
    accept(d) {
      takeFile(d);
      source = d.source;
      sourceLacks = null;
      file.unwritten = false;
      file.savedSteps = d.steps;
      history.present = configuration();
      if (draftRef) void discardDraft().then((gone) => {
        if (!gone) draftTimer = setTimeout(() => flushDraft(), 5000);
        else if (dirty()) flushDraft();
      });
      else if (draftCode !== "unreadable") clearDraft();
      mine!.graph = state.baseline;
      mine!.steps = JSON.stringify(d.steps);
      state.apart = true;
      state.busy = state.inert = state.localRun = false;
      if (state.liveRun?.starting && ownEntry()?.where) state.liveRun = null;
      settle();
      redraw();
      scheduleProgress(0);
    },
  };
  try {
    if (op === "save" || op === "run") {
      // Run does not take a draft token. Renew it before publishing an edited
      // draft so a superseded tab cannot run a stale definition.
      const renew = op === "run" && dirty() && !!draftRef;
      if (unconfirmed() || renew) await flushDraft(false, renew);
      if (draftCode === "draft_changed" && !other && !payload.replace) {
        // The other tab may have saved or discarded since: then nobody stands in the way.
        const now = await draftRequest("get", { id: draftPath ? null : draftRef?.id ?? theirs?.id ?? mint, path: draftPath });
        if (!now.draft && !now.ignored) release();
        else {
          theirs = now.draft ?? theirs;
          // Where both hold the same, saving replaces nothing of theirs.
          if (op === "save" && theirs && (await compareWith(state.revision!, theirs.state)).same) {
            Object.assign(payload, { replace: true, ...(source === null ? {} : { base: source }) });
          } else if (op === "save") {
            conflict(await disk(), "", true);
            return;
          }
        }
      }
      if (!payload.replace && (draftCode === "draft_changed" || draftCode === "draft_secret" || (renew && draftError))) {
        // The notice alone is easy to miss: say why the click did nothing.
        state.alert = draftError;
        // Where both versions are still here, the choice is offered again.
        if (other) setTimeout(() => offerDraft(true));
        return;
      }
      if (draftRef && op === "save" && !draftLocked) payload.draft = draftPair();
    }
    if (op === "save" || op === "run") {
      const unsavedCode = codeFiles.dirty();
      // The code goes first: the job is not left naming a file which was not written.
      const unwritten = await codeFiles.write(op === "run");
      if (unwritten) {
        state.alert = unwritten;
        state.msg = "";
        return;
      }
      wroteCode = unsavedCode;
      // The counts on the cards were of the code which the file held before.
      if (unsavedCode) forgetResults();
      // A save of the code alone leaves the job's file as it is.
      if (op === "save" && payload.unchanged && !payload.replace && !job()?.fresh && !file.unwritten) {
        state.msg = "";
        return;
      }
    }
    const send = async () => readData(await request(op, payload));
    let d = await send();
    if (d.pending) d = await finished(d.pending);
    if (op === "run" && !state.apart) mine = null;
    if (d.python_ask) {
      state.msg = "";
      state.liveRun = null;
      return d.python_ask;
    }
    if (state.apart && op === "run") {
      // What the user does at this moment comes first.
      while (state.busy) await new Promise((next) => setTimeout(next, 50));
      if (state.editing || state.after) restore = page.rememberField();
      state.busy = true;
      edited = graphKey() !== mine!.graph;
    }
    // Nothing was written, so the same request can go again.
    if (d.error === "draft_changed" && payload.draft && (await adoptOwnDraft())) {
      payload.draft = draftPair();
      d = await send();
    }
    if (op === "run" || op === "preview") answered = d;
    if (op === "open" && initialDraft && !d.steps && !job().fresh) {
      const suggestion = await editorRead("suggest", { name: job().filename });
      if (suggestion.filename) {
        state.job = { filename: suggestion.filename, fresh: true };
        d = await editorRead("open", { job: state.job });
      }
    }
    if (d.error?.startsWith?.("draft_")) {
      draftFailure(d);
      state.alert = draftError;
      return;
    }
    if (d.already_running) {
      state.following = true;
      state.alert = d.error;
      state.msg = t("running");
      return;
    }
    if (d.conflict) {
      conflict(await disk());
      return;
    }
    if (d.duplicate !== undefined) state.alert = d.error;
    if (!d.steps) {
      const { key, error } = namedStep(d.error);
      if (key) { state.sel = key; state.es = null; d.error = error; }
      state.alert ||= d.error;
      if (key) page.shown({ key, columns: repeatedKey(d.error) }, "dedupe");
      throw Error(d.error);
    }
    if (edited) {
      // The page holds later edits. They stay, and the counts of the run are in its history.
      state.revision = d.revision;
      state.runs = d.runs || [];
      rememberOutcome(d);
      recovery.view = null;
      forgetResults();
      // The page is not what failed, so the failure is said of the last attempt.
      if (state.lastFailure) state.lastFailure.signature = null;
      state.msg = d.downstream_failed ? t("success") : d.error ? failedText()
        : d.cancelled || d.no_new_files ? "" : t("success");
      state.alert = d.downstream_failed ? laterFailure(d) : d.error || "";
      if (d.resume_refusal) refuseResume(d.resume_refusal, payload.run_id);
      const early = d.cancelled || (stopAsked && !!d.error && nothingLoaded(d));
      state.notice = [early || (op === "run" && !d.error) ? stopSaid(!!early) : "", d.no_new_files ? t("noNewFiles") : "", ...(d.skip_notes || [])].filter(Boolean).join(" · ");
      answered = null;
      // The draft was written for the file as it was before the run.
      void flushDraft(false, true);
      return;
    }
    if (["run", "save"].includes(op)) { source = d.source; sourceLacks = null; file.unwritten = false; keepLost(null); }
    if (op == "run" || op == "save") {
      // Once taken, the steps are in the page already. Drawn anew, they would
      // close what the user has opened in their settings.
      if (op === "run" && state.apart && JSON.stringify(d.steps) === mine!.steps) {
        state.revision = d.revision;
        draftPath = d.draft_path;
      } else {
        takeFile(d);
        // A removal which was lost is asked again, as a write is.
        if (op === "run" && draftRef && !(await discardDraft())) draftTimer = setTimeout(() => flushDraft(), 5000);
        else if (draftCode !== "unreadable") clearDraft();
      }
      if (d.draft_warning) { draftError = t("draftCleanup"); draftNotice(); }
    }
    if (["open", "run", "save"].includes(op)) file.savedSteps = d.steps;
    state.runs = d.runs || [];
    if (d.code_taken) state.codeTaken = d.code_taken;
    state.historyJob = d.history_job || state.historyJob;
    state.notice = "";
    let diskUndo: string | undefined;
    if (op == "open") {
      state.connections = d.connections || [];
      state.connectionKinds = d.connection_kinds || {};
      state.remoteCatalog = d.catalog != "local";
      state.title = d.catalog == "local" ? d.file : d.file + " · " + d.catalog;
      let draft: any = await restoreDraft(d);
      // Its own run may have registered the file since the draft was written.
      // Also where only the registration moved: the file and its cards are the same.
      const follows = !!draft?.steps && draft.revision !== d.revision && !d.missing &&
        ((!!draft.cards && asOpened(d, draft.base, draft.cards)) || (await disk(draft.revision)).own_run);
      if (follows) draft.revision = d.revision;
      // A draft of an earlier version which the file now holds, as after a Save
      // which the server did not live to answer: the page opens on the file.
      let alreadySaved = false;
      if (draft?.steps && draft.revision !== d.revision && !d.missing) {
        const found = await compareWith(d.revision, undefined,
          { steps: draft.steps, run_date: draft.run_date ?? null, ...(draft.base ? { base: draft.base } : {}) });
        if (found.same) {
          const held = openGraph(draft.steps, page.otherNames());
          for (const [key, edge] of draft.pendingInsert || []) if (held.N[key]) held.N[key].insert = edge;
          for (const [key, placing] of draft.placing || []) if (held.N[key]) held.N[key].placing = placing;
          for (const key of draft.newTables || []) if (held.N[key]) held.N[key].tableKind = "new";
          alreadySaved = !holdsMore(found, held);
        }
        if (alreadySaved) {
          if (draftRef && !draftLocked) await dropDraft().catch(() => {});
          release();
          draft = { sel: draft.sel, tab: draft.tab, revision: d.revision };
        }
      }
      if (payload.refresh && d.missing) {
        conflict(d);
        return;
      }
      state.unopened = false;
      file.unwritten = !!d.missing;
      source = draft?.base ?? d.source;
      sourceLacks = draft?.without ?? null;
      state.gone = d.gone && !draft?.steps
        ? fill(d.registered ? t("fileGoneRegistered") : t("fileGoneOpened"), { file: d.gone }) : "";
      state.revision = d.revision;
      let review = !!(payload.refresh || draft?.reviewReload || (draft?.steps && draft.revision !== state.revision));
      const had = payload.refresh ? state.sel : null;
      replaceGraph(d.steps, page.otherNames());
      state.runDate = state.savedRunDate = rdRuleOf(d.run_date);
      state.baseline = graphKey();
      const edited = !!draft?.steps;
      if (edited) {
        const diskNodes = state.N, diskEdges = state.E;
        // A new job has nothing on disk, so the draft is where undo starts.
        if (draft.revision === state.revision && !job()?.fresh) diskUndo = configuration();
        try {
          replaceGraph(draft.steps, page.otherNames());
          state.runDate = draft.run_date ?? null;
          for (const [key, autoRaw, suggestId] of draft.automatic || []) if (Object.hasOwn(state.N, key)) Object.assign(state.N[key], { autoRaw, suggestId });
          for (const [key, edge] of draft.pendingInsert || []) if (state.N[key]) state.N[key].insert = edge as any;
          for (const [key, placing] of draft.placing || []) if (state.N[key]) state.N[key].placing = placing;
          for (const key of draft.newTables || []) if (state.N[key]) state.N[key].tableKind = "new";
          keptGraph = draft.unkept || draftCode === "draft_changed" ? null : graphKey();
        } catch {
          state.N = diskNodes;
          state.E = diskEdges as Edge[];
          state.runDate = state.savedRunDate;
          state.sel = Object.keys(state.N).at(-1) ?? null;
          draftRef = null;
          draftLocked = true;
          draftError = t("draftIgnored");
          restored = false;
        }
        draftNotice();
        if (follows || draft.unkept) void flushDraft(false, true);
      }
      // A job opens on its whole flow, with no step chosen until one is pressed. A draft says where its
      // tab stood, and a failed step is still opened below. Read again, the choice stays as it was.
      state.sel = had !== null && had in state.N ? had : null;
      if ((!draftLocked || draftCode === "draft_changed") && draft && draft.sel in state.N) {
        state.sel = draft.sel;
        state.tab = draft.tab === "search" ? "search" : "main";
      }
      state.review = null;
      // A draft which says what the file says, as after leaving while a run
      // was writing it, leaves nothing to ask or to review.
      if (restored && draft.revision !== state.revision && !dirty()) {
        await discardDraft();
        draft.revision = state.revision;
        source = d.source;
        sourceLacks = null;
        restored = review = false;
      }
      if (review) showTargets();
      if (alreadySaved) state.notice = t("sameSaved");
      if (restored && draft.revision !== state.revision) {
        state.baseline = "changed";
        history.present = configuration();
        state.revision = draft.revision || "unknown";
        conflict(d);
        return;
      }
    }
    if (["open", "run", "save"].includes(op)) {
      if (op === "open") {
        resetHistory();
        if (diskUndo) history.previous.push(diskUndo);
      }
      history.present = configuration();
      state.removed = "";
    }
    if (d.no_new_files)
      state.notice = d.last_load
        ? t("noNewSince").replace("{time}", new Date(d.last_load.started).toLocaleString(document.documentElement.lang))
        : t("noNewFiles");
    // Live rows require a version match from /progress first.
    if (op === "open" && state.runs[0]?.status === "running") d.results = Object.create(null);
    applyResults(d, d.cancelled ? "open" : op);
    // A draft is shown over the job which ran: what it does not change stays.
    if (op === "open" || op === "run") keepResults(dirty() ? state.baseline! : graphKey());
    if (op === "open" && dirty()) {
      clearResults();
      showResults();
    }
    if (op === "open" && !payload.refresh && !d.counts_version) state.sel = Object.keys(state.N).find((k) => state.S[k] === "failed") ?? state.sel;
    if (op === "run") {
      const notes = [...emptiedNotes(d), ...(d.skip_notes || []), ...Object.values(d.results).map(rawNote).filter(Boolean)];
      if (d.version_kept === false) notes.push(t("versionNotKept"));
      if (notes.length) state.notice = notes.join(" · ");
    }
    if (op === "run" && stopAsked && !d.cancelled) {
      if (!d.error && !d.downstream_failed) state.notice = t("lineFinished");
      else if (d.error && nothingLoaded(d)) state.notice = t("lineStoppedEarly");
    }
    if (op === "save" && d.skip_notes) state.notice = d.skip_notes.join(" · ");
    if (d.cancelled) {
      state.notice = stopSaid(true);
      // Nothing ran: how the run before this one ended is not the present state.
      state.msg = "";
      return;
    }
    // The step whose settings were turned to while the run went on is not taken away.
    const inStep = op === "run" && (state.editing || state.after || opens.count !== opens.atRun) && !state.looking;
    if (op == "run" || op == "rollback") state.tab = "main";
    if (d.downstream_failed) {
      // This job's own steps are done. The failure belongs to a later job.
      state.msg = t("success");
      state.alert = laterFailure(d);
    } else if (d.error) {
      const key = Object.keys(state.N).find((k) => state.S[k] === "failed") || d.failure?.step;
      if (!inStep) {
        state.sel = key ?? state.sel;
        state.es = null;
      }
      state.msg = failedText();
      // A stop is said with what was loaded, and is no error.
      if (!state.runs[0]?.stopped && (!key || !state.N[key]?.error)) {
        state.alert = d.error;
        const at = /^([^:\s]+): /.exec(d.error);
        if (at && state.N[at[1]]) page.shown({ key: at[1], columns: repeatedKey(d.error) }, "dedupe");
      }
      if (d.resume_refusal) refuseResume(d.resume_refusal, payload.run_id);
      return;
    }
    if (d.history_error) {
      state.alert = t("historyError");
      state.alertTitle = d.history_error;
    }
    state.msg = ({
      open: !dirty() && state.runs[0] && !d.counts_version ? runText(state.runs[0]) : "",
      save: "",
      run: d.no_new_files ? "" : t("success"),
      rollback: t("restored"),
    } as Record<string, string>)[op];
  } catch (e: any) {
    unheard = op === "run" && state.apart;
    // The word by the title is about runs. A save which failed says so in the alert.
    if (op !== "save") state.msg = t("failed");
    state.alert ||= t("actionError");
    state.alertTitle = e.message;
    if ((op === "save" || op === "run") && job()?.fresh && e.name === "TypeError" && payload.steps) {
      keepLost({ filename: job().filename, sent: { steps: payload.steps, run_date: payload.run_date }, graph: sentGraph });
      askAfterLost();
    }
    if (op == "open") {
      if (state.revision) {
        conflict(await disk(), e.message);
        return;
      }
      state.N = Object.create(null);
      state.E = [];
      state.sel = null;
      state.unopened = true;
      // A lost request says nothing about the file. Nothing on this page can be
      // pressed until it is open, so it is asked again without a button.
      again = e.name === "TypeError" && e.message.startsWith(t("serverDown"));
      if (again) openAgain = setTimeout(startEditor, 2000);
      // The reason stands under the copy notice: not in both.
      document.querySelectorAll("#copyNotice p").forEach((line) => {
        if (line.textContent === state.alert) line.remove();
      });
    }
  } finally {
    // Two files were to be written: which one was is said beside why the other was not.
    if (op === "save" && wroteCode && state.alert && state.baseline !== graphKey()) state.alert = t("pyJobNotSaved") + " " + state.alert;
    state.localRun = false;
    if (op === "run") {
      mine = null;
      state.apart = state.editing = state.after = false;
      // It is over, before the next answer about the line says so.
      const others = (e: LineEntry) => e.job !== state.lineJob;
      if (state.line && !state.following) state.line = { ...state.line, running: state.line.running.filter(others), waiting: state.line.waiting.filter(others) };
    }
    state.liveRun = null;
    state.busy = false;
    if (op === "open") {
      askingAgain = again;
      watchOpen(false);
    }
    lastProgress = null;
    scheduleProgress(0);
    state.inert = false;
    redraw();
    restore?.();
    // After all is drawn, so that the step stays on the part to choose.
    if (answered) page.shown(answered, "stopped");
    // What the address asks to show waits for the job to be there.
    if (op == "open" && !again) {
      // The whole graph is fitted again, whatever the zoom was, before a run is shown over it.
      emit("opened");
      page.shown(null, "opened");
    }
    if (op === "run" && !state.following && !state.conflict) refresh();
  }
}
// A second press while the first is on its way would only say to wait, and the
// sentence would stay over a job which was saved.
let saving = false;
export async function save() {
  if (saving) return;
  proposals.take();
  saving = true;
  try {
    if (codeFiles.naming.size) await codeFiles.named();
    await action("save", { steps: serialize() });
  }
  finally { saving = false; }
}
// A header line which is highlighted and not yet in the job is something to save.
export const canSave = () => !!state.baseline && (state.baseline !== graphKey() || codeFiles.dirty() || proposals.pending());

/** The file of a new code step is named by the server, which knows what every
 * job and tab has taken. Without an answer the page's own name stays. */
async function nameCode(key: string) {
  const step = state.N[key];
  if (!step || (step.t !== "py" && step.t !== "collect")) return;
  const was: string = step.c[0][1];
  if (!was) return;
  let done = () => {};
  codeFiles.naming.set(was, new Promise((resolve) => (done = resolve)));
  const taken = Object.values(state.N).filter((n) => n !== step && (n.t === "py" || n.t === "collect")).map((n) => n.c[0][1]);
  try {
    const named = await readData<{ code?: string }>(await request("python", { job: state.job, op: "name", step: key, taken }));
    if (named.code && named.code !== was) renameCode(was, named.code);
  } catch {
    // Saving never writes over a file which the step did not read.
  } finally {
    codeFiles.naming.delete(was);
    done();
    redraw();
  }
}

/** Start what goes on by itself: drafts after edits, polling, the checks on return, leaving. */
export function startSession() {
  let removedTimer: ReturnType<typeof setTimeout>;
  // The role changed while the page is open: drawn anew, with what was typed.
  let edits = has("jobs.edit");
  onMe(() => {
    const now = has("jobs.edit");
    if (now && !edits && dirty()) queueDraft();
    edits = now;
    redraw();
  });
  on("edited", () => {
    queueDraft();
    clearResults();
    showResults();
    state.removed = "";
    if (state.review) showTargets();
  });
  on("typed", (written) => {
    if (written) forgetResults();
    clearResults();
    showResults();
    redraw();
  });
  on("removed", (said: string) => {
    state.removed = said;
    clearTimeout(removedTimer);
    removedTimer = setTimeout(() => { state.removed = ""; redraw(); }, 6000);
    redraw();
  });
  on("amended", queueDraft);
  on("added", (key: string) => void nameCode(key));
  on("undone", () => {
    state.removed = "";
    if (state.review) showTargets();
    clearResults();
    showResults();
    queueDraft();
    if (!dirty()) flushDraft();
    if (recovery.view && graphKey() === recovery.view.graph) applyResults(recovery.view.d, "open");
  });
  silent.leaving = () => leaving;
  sendThrough((action, body, signal) => request(action, body, { signal }));
  silent.unsaved = () => !!dirty();
  silent.asked = changing;
  silent.waited = (route, body) => clicked || seeking(route, body);
  let presses = 0;
  document.addEventListener("click", () => presses++, true);
  silent.presses = () => presses;
  silent.shows = (sentence) => state.alert === sentence;
  // What was said before the server went silent is said again when it answers.
  let shown = "", under = "";
  silent.show = (sentence) => {
    if (state.alert !== shown) under = state.alert;
    state.alert = shown = sentence;
    redraw();
  };
  silent.clear = (sentence) => {
    if (state.alert === sentence) state.alert = under;
    if (!state.alert || state.alert !== under) state.alertTitle = "";
    redraw();
  };
  window.addEventListener("beforeunload", (e) => {
    // Typed code survives a reload, in this tab, and not a closed one.
    if (!leaving && (unconfirmed() || codeFiles.dirty())) {
      if (unconfirmed()) flushDraft(true);
      e.preventDefault();
      e.returnValue = true;
    }
  });
  window.addEventListener("pageshow", () => (leaving = false));
  window.addEventListener("pagehide", () => { if (!leaving && unconfirmed()) flushDraft(true); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !leaving && unconfirmed()) flushDraft(true);
    scheduleProgress(0);
  });
  // The answers about steps are dropped by their own listener, in server.ts.
  window.addEventListener("focus", () => refresh(true));
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    if (!unconfirmed()) return startEditor();
    refresh();
  });
}

