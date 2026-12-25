// The job's file, its draft and what is asked of the server: open, save, run,
// preview, rollback, the progress of a run, and leaving. A port of index.html's
// action() and what stands around it; the order of the steps is kept.
import { fill, t } from "./i18n.ts";
import { num } from "./values.ts";
import { sendThrough } from "../api/client.ts";
import { editorRead, readData, repeatedKey, request, silent } from "./server.ts";
import {
  emit,
  configuration, dirty, graphKey, history, on, redraw, replaceGraph, resetHistory, selectStep, serialize, state,
} from "./store.ts";
import {
  applyResults, canResume, rawNote, recovery, resumeReason, statusText,
} from "./outcome.ts";
import type { Edge } from "./types.ts";
import { frameCheck } from "./checks.ts";
import { drop, read, write } from "./kept-in-browser.ts";

/** What only the page can do. Set by editor/page.ts. */
export const page = {
  /** Show the first unfinished setting; true when there is one. */
  focusMissing: (): boolean => false,
  /** The date the next request runs for, and the run date dialog's choice. */
  runDateFor: (_op: string): string | null => null,
  shown: (_d: any, _op: string) => {},
  /** The step frame's part of an action; returns what to do after it. */
  acting: (_op: string): (() => void) => () => {},
  /** Keeps the focused field through a save. */
  rememberField: (): (() => void) => () => {},
  dialogOpen: () => !!document.querySelector("dialog[open]"),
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
let draftTimer: ReturnType<typeof setTimeout>, writing: Promise<boolean> | null = null;
let draftError = "", draftLocked = false, restored = false, editedSinceRestore = false, draftName = "", draftCode = "";
let initialDraft: any, readRetry: ReturnType<typeof setTimeout>;
/** A draft request got no answer: a draft this page does not know of may be on disk. */
let unanswered = false;
/** A draft on disk which is not what this tab holds: the user has to choose. */
let other: { id: string; token: string } | null = null;
let pending: any, checking: Promise<boolean> | null = null;
/** The draft which went with a save or a removal whose answer has not come. */
let savedDraft: string | null = null;
// The YAML this job was read from, kept in case the file goes.
let source: string | null = null, sourceLacks: string[] | null = null;
// A new job: no file yet, so none it can be saved to.
export const file = { unwritten: false, savedSteps: null as any };
export let leaving = false;
export const setLeaving = (value: boolean) => void (leaving = value);

const currentDraftId = () => new URL(location.href).searchParams.get("draft");
const draftPair = () => draftRef && { id: draftRef.id, token: draftRef.token };

export function draftNotice() {
  const kept = !!draftRef && keptGraph === graphKey();
  const message = draftError || (restored ? (editedSinceRestore && kept ? t("draftKept") : t("draftRestored")) : "");
  state.draft = { message, error: !!draftError, discard: !!draftRef && !draftLocked, kept: !restored && !draftError && kept ? t("draftKept") : "", stored: kept };
  redraw();
}
function draftFailure(e: any) {
  draftCode = e.error;
  draftLocked = draftCode === "draft_changed";
  draftError = draftLocked ? t("draftChanged") :
    e.error === "draft_secret" ? t("draftSecret") + " " + [e.step, e.field].filter(Boolean).join(" · ") :
    t("draftUnavailable") + " " + (e.reason || "");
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
  draftRef = keptGraph = other = null;
  restored = draftLocked = unanswered = false;
  draftCode = draftError = "";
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
function draftState() {
  const { N, sel, tab, runDate, savedRunDate } = state;
  return { steps: serialize(true), sel, tab, reviewReload: !!state.review, filename: job()?.filename,
    ...(source === null ? {} : { base: source }),
    ...(sourceLacks ? { without: sourceLacks } : {}),
    ...(runDate || savedRunDate ? { run_date: runDate } : {}),
    automatic: Object.entries(N).filter(([, n]) => n.autoRaw || n.suggestId).map(([k, n]) => [k, !!n.autoRaw, !!n.suggestId]),
    pendingInsert: Object.entries(N).filter(([, n]) => n.insert).map(([key, n]) => [key, n.insert]),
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
async function adoptOwnDraft() {
  // Where the answer to the first write was lost, only the path finds it.
  if (!draftRef && !draftPath) return false;
  // Without an answer nothing is known about the other writer: the failure of this
  // read is what is said, and the write is tried again.
  const data = await draftRequest("get", { id: draftRef?.id ?? null, path: draftPath });
  const record = data.draft;
  // A save or a removal takes its draft away. Where its answer was lost, nobody else did that.
  if (!record && draftRef && draftRef.id === savedDraft) {
    draftRef = keptGraph = null;
    savedDraft = null;
    return true;
  }
  if (!record || record.token === draftRef?.token || !sentDrafts().includes(sentAs(record.state))) return false;
  draftRef = { id: record.id, token: record.token };
  keptGraph = null;
  return true;
}
// The answer may be lost with the draft already gone: the page no longer counts
// it as kept, and knows that it was this tab which took it away.
async function dropDraft(exiting = false) {
  keptGraph = null;
  savedDraft = draftRef!.id;
  await draftRequest("drop", draftPair(), exiting);
}
// Serialize writes, including a clean undo that arrives during a put.
export async function flushDraft(exiting = false, renew = false): Promise<boolean> {
  clearTimeout(draftTimer);
  if (writing) return writing;
  if (!state.baseline || draftLocked) return false;
  writing = (async () => {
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
            const data = await draftRequest("put", { path: draftPath, id: null, token: null, ...draftPair(),
              name: draftName, revision: job()?.fresh ? null : state.revision, state: s }, exiting);
            draftRef = data;
            keptGraph = graph;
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
      draftFailure(e);
      if (!draftLocked && e.error !== "draft_secret" && !exiting) draftTimer = setTimeout(() => flushDraft(), 5000);
      return false;
    }
  })();
  try { return await writing; } finally { writing = null; }
}
async function discardDraft() {
  clearTimeout(draftTimer);
  if (writing) await writing;
  try {
    if (draftRef) await dropDraft();
    clearDraft();
    return true;
  } catch (e) { draftFailure(e); return false; }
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
  state.conflict = { detail: draftError, loadDisabled: false };
  redraw();
}
let openAgain: ReturnType<typeof setTimeout>;
let opening = false;
export async function startEditor() {
  clearTimeout(readRetry);
  clearTimeout(openAgain);
  const draftId = currentDraftId();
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
      redraw();
      return;
    }
  }
  await action("open");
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
  try {
    const data = initialDraft ? { draft: initialDraft } : draftPath ? await draftRequest("get", { id: null, path: draftPath }) : {};
    initialDraft = null;
    if (data.ignored) throw data;
    if (data.aside) {
      draftError = t("draftAside") + " " + data.aside;
      draftNotice();
    }
    const record = data.draft;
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
const disk = async () => readData(await request("revision", { job: state.job }));

function showTargets() {
  const modes: Record<string, string> = { append: t("append"), create: t("create"), overwrite: t("overwrite"), upsert: t("upsert"), replace_date: t("rdReplace") };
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
  if (mode === "replace_date") return t("rdReplaceCard") + (n.dateColumn ? " · " + n.dateColumn : "");
  return ({ append: t("tbAppendOnly"), overwrite: t("tbOverwrite"), create: t("tbCreate") } as Record<string, string>)[mode] || mode;
}
export function reviewed() {
  state.review = null;
  redraw();
}

export function conflict(current: any, error = "") {
  if (job()?.fresh && !draftPath) {
    state.alert = t("jobTaken");
    redraw();
    return;
  }
  pending = current;
  const lacks = current.missing && sourceLacks?.length
    ? " " + t("fileGoneLacks").replace("{parts}", () => sourceLacks!.map((k) => (k === "comments" ? t("fileGoneComments") : k)).join(", "))
    : "";
  state.conflict = { detail: error || (current.missing ? t("fileGone") + lacks : ""), loadDisabled: !!job()?.fresh || !!current.missing };
  redraw();
}
export async function loadFile() {
  // The other version is the draft, which opening the job restores.
  if (other) {
    state.conflict = null;
    redraw();
    action("open");
    return;
  }
  if (job()?.fresh || !(await discardDraft())) return;
  state.conflict = null;
  redraw();
  action("open", { refresh: true });
}
export async function keepEdits() {
  state.conflict = null;
  redraw();
  if (other) {
    // Mine takes the other's place as the draft, and is saved from there.
    draftRef = other;
    other = keptGraph = null;
    draftLocked = false;
    draftCode = draftError = "";
    if (!(await flushDraft())) return;
  }
  action("save", { steps: serialize(), revision: pending.revision, replace: true, ...(source === null ? {} : { base: source }) });
}

let recheck = false;
/** Whether a button waits for a read it cannot go on without. */
let clicked = false;
export function waitedFor(on: boolean) {
  clicked = on;
}
export function refresh(focused = false): Promise<boolean> | boolean {
  // A post-run check may have read the file before focus returned. A button
  // activated by this focus event must await both reads.
  if (checking) {
    if (focused) recheck = true;
    return checking;
  }
  if (state.busy || !state.revision || page.dialogOpen()) return false;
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
    if (current.missing || state.baseline !== graphKey()) {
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
    const { run, same_version, waiting } = await post("progress", { job: state.job, steps, run_date: state.runDate });
    if (poll.signal.aborted || graph !== graphKey() || run === undefined) return;
    if (waiting && (state.localRun || state.following)) {
      state.msg = t("waiting");
      state.liveRun = { waiting: true, steps: {} };
      redraw();
      return;
    }
    const key = JSON.stringify([run, same_version, graph], (name, value) =>
      name === "duration" && typeof value === "number" ? Math.floor(value) : value);
    if (lastProgress === key) return;
    if (run?.status === "running") {
      state.previewGraph = null;
      state.notice = "";
      if (!state.liveRun) returnFocus = page.rememberField();
      state.liveRun = run;
      liveGraph = same_version ? graph : null;
      state.liveMatched = !!same_version;
      state.alert = state.following ? t("jobRunning") : "";
      state.msg = [t("running"), num(run.completed) + "/" + num(run.total), num(Math.floor(run.duration || 0)) + t("sec")].join(" · ");
      redraw();
    } else if (!state.localRun) {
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
        state.previewGraph = null;
        state.notice = "";
        applyResults(d, "open", true);
        state.alert = "";
        state.msg = run.status === "success" ? t("completed") : statusText(run.status);
      }
      if (state.following || state.liveRun || (changed && same_version)) {
        if (state.following && state.alert === t("jobRunning")) state.alert = "";
        if (state.following && !state.liveRun && !changed) state.msg = "";
        state.following = false;
        if (state.liveRun && !same_version) state.msg = run ? statusText(run.status) : "";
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
      scheduleProgress(state.liveRun || state.localRun ? 1000 : 3000);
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
  if (!state.previewGraph) state.notice = "";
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

/** A request of the user: open, save, run, verify or rollback. */
export async function action(op: string, payload: any = {}) {
  const after = page.acting(op);
  try { await perform(op, payload); }
  finally { after(); }
}
async function perform(op: string, payload: any) {
  const restore = op === "save" ? page.rememberField() : null;
  if (!state.busy && ["save", "verify", "run"].includes(op)) {
    const unfinished = Object.keys(state.N).find((k) => state.N[k].insert);
    if (unfinished) {
      selectStep(unfinished, true);
      // A value to correct is said first, as for a step which is in place.
      const { bad, missing } = frameCheck(unfinished);
      state.alert = bad?.message || missing.find((f) => f.message)?.message || t("finishInsert");
      redraw();
      return;
    }
    if (page.focusMissing()) return;
  }
  if (op !== "open" && !payload.replace) {
    const requested = state.revision;
    // The read of the revision is part of what was asked: if it is lost, the sentence stays.
    clicked = true;
    const current = await refresh();
    clicked = false;
    if (!current) {
      if (!page.dialogOpen()) state.alert ||= state.busy ? t("actionBusy") : t("actionError");
      redraw();
      return;
    }
    if (op !== "verify" && state.revision !== requested) {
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
  if (payload.steps) {
    payload.run_date = state.runDate;
    // A resumed run keeps the date it was started with.
    const date = payload.resume ? null : page.runDateFor(op);
    if (date) payload.date = date;
  }
  if (op === "run" && !payload.resume) payload.run_id = crypto.randomUUID().replaceAll("-", "");
  if (state.busy) {
    state.alert = t("actionBusy");
    redraw();
    return;
  }
  state.busy = true;
  state.localRun = op === "run";
  if (state.localRun) { state.written = new Set(); state.receipt = null; }
  lastProgress = null;
  // Give the run request time to register before the first progress read.
  scheduleProgress(state.localRun ? 100 : 0);
  state.pick = null;
  state.alert = state.alertTitle = "";
  // Only a run takes the header: what it last said stays through a save or a preview.
  if (op === "run") state.msg = t("running");
  state.inert = true;
  if (state.localRun) {
    state.previewGraph = null;
    // What the run finds takes the place of what was shown before it.
    state.flowing = false;
    state.notice = "";
    state.liveRun = { starting: true, steps: {} };
    state.liveMatched = false;
  }
  redraw();
  let answered: any = null, again = false;
  opening = op === "open";
  try {
    if (op === "save" || op === "run") {
      // Run does not take a draft token. Renew it before publishing an edited
      // draft so a superseded tab cannot run a stale definition.
      const renew = op === "run" && dirty() && !!draftRef;
      if (unconfirmed() || renew) await flushDraft(false, renew);
      if (draftCode === "draft_changed" || draftCode === "draft_secret" || (renew && draftError)) {
        // The notice alone is easy to miss: say why the click did nothing.
        state.alert = draftError;
        // Where both versions are still here, the choice is offered again.
        if (other) setTimeout(() => offerDraft(true));
        return;
      }
      if (draftRef && op === "save") {
        payload.draft = draftPair();
        savedDraft = draftRef.id;
      }
    }
    const send = async () => readData(await request(op, payload));
    let d = await send();
    if (op === "save") savedDraft = null;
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
      if (op === "verify" && (payload.against || payload.tolerance)) state.report = { failed: d.error };
      const { key, error } = namedStep(d.error);
      if (key) { state.sel = key; state.es = null; d.error = error; }
      state.alert ||= d.error;
      if (key) page.shown({ key, columns: repeatedKey(d.error) }, "dedupe");
      throw Error(d.error);
    }
    if (["run", "save"].includes(op)) { source = d.source; sourceLacks = null; file.unwritten = false; }
    if (op == "run" || op == "save") {
      if (job()?.fresh || (currentDraftId() && job()?.filename)) {
        job().fresh = false;
        window.history.replaceState(null, "", "/?file=" + encodeURIComponent(job().filename));
      }
      state.revision = d.revision;
      draftPath = d.draft_path;
      state.runDate = state.savedRunDate = rdRuleOf(d.run_date);
      const selected = d.remap?.[state.sel!] ?? state.sel;
      replaceGraph(d.steps, page.otherNames());
      if (selected && state.N[selected]) state.sel = selected;
      state.baseline = graphKey();
      // A removal which was lost is asked again, as a write is.
      if (op === "run" && draftRef && !(await discardDraft())) draftTimer = setTimeout(() => flushDraft(), 5000);
      else if (draftCode !== "unreadable") clearDraft();
      if (d.draft_warning) { draftError = t("draftCleanup"); draftNotice(); }
    }
    if (["open", "run", "save"].includes(op)) file.savedSteps = d.steps;
    if (op != "verify") {
      state.runs = d.runs || [];
      state.previewGraph = null;
      state.notice = "";
    }
    let diskUndo: string | undefined;
    if (op == "open") {
      state.connections = d.connections || [];
      state.connectionKinds = d.connection_kinds || {};
      state.title = d.catalog == "local" ? d.file : d.file + " · " + d.catalog;
      const draft: any = await restoreDraft(d);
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
          keptGraph = graphKey();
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
      }
      if (!draftLocked && draft && draft.sel in state.N) {
        state.sel = draft.sel;
        state.tab = draft.tab;
      }
      state.review = null;
      if (review) showTargets();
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
    applyResults(d, op);
    if (op === "open" && dirty()) clearResults();
    if (op === "open" && !payload.refresh && !d.counts_version) state.sel = Object.keys(state.N).find((k) => state.S[k] === "failed") ?? state.sel;
    if (op === "run") {
      const notes = [...(d.skip_notes || []), ...Object.values(d.results).map(rawNote).filter(Boolean)];
      if (d.version_kept === false) notes.push(t("versionNotKept"));
      if (notes.length) state.notice = notes.join(" · ");
    }
    if (op == "verify") {
      state.previewGraph = graphKey();
      const bad = !d.ok || !!d.errors?.length;
      state.notice = d.ok ? (state.review ? t("fileReloaded") + " " : "") + t(bad ? "previewFailed" : "notLoaded") : "";
      state.report = d;
      state.msg = d.ok ? t("preview") : "";
      return;
    }
    if (op == "run" || op == "rollback") state.tab = "main";
    if (d.downstream_failed) {
      // This job's own steps are done. The failure belongs to a later job.
      state.msg = t("completed");
      state.alert = [t("downstreamFailed"), d.downstream_resumable ? t("downstreamResume") : t("downstreamFix")].join(" ")
        .replaceAll("{job}", () => d.downstream_failed)
        .replace("{error}", () => d.error.replace(/\.?$/, "."));
    } else if (d.error) {
      const key = Object.keys(state.N).find((k) => state.S[k] === "failed") || d.failure?.step;
      state.sel = key ?? state.sel;
      state.es = null;
      state.msg = state.runs[0]?.status === "partial" ? t("partialRun") : t("failed");
      if (!key || !state.N[key]?.error) {
        state.alert = d.error;
        const at = /^([^:\s]+): /.exec(d.error);
        if (at && state.N[at[1]]) page.shown({ key: at[1], columns: repeatedKey(d.error) }, "dedupe");
      }
      if (d.resume_refusal) {
        // Never bind a refused retry to a newer run returned by history.
        const refused = { available: false, reason: d.resume_refusal };
        if (state.outcome && state.outcome.run_id === payload.run_id) {
          state.outcome.resume = refused;
          state.alert = "";
        } else {
          state.outcome = null;
          state.alert = resumeReason(refused);
        }
      }
      return;
    }
    if (d.history_error) {
      state.alert = t("historyError");
      state.alertTitle = d.history_error;
    }
    state.msg = ({
      open: !dirty() && state.runs[0] && !d.counts_version ? statusText(state.runs[0].status) : "",
      save: "",
      run: d.no_new_files ? "" : t("completed"),
      rollback: t("restored"),
    } as Record<string, string>)[op];
  } catch (e: any) {
    state.msg = t("failed");
    state.alert ||= t("actionError");
    state.alertTitle = e.message;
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
    state.localRun = false;
    state.liveRun = null;
    state.busy = opening = false;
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
  saving = true;
  try { await action("save", { steps: serialize() }); }
  finally { saving = false; }
}
export const canSave = () => !!state.baseline && state.baseline !== graphKey();

/** Start what goes on by itself: drafts after edits, polling, the checks on return, leaving. */
export function startSession() {
  let removedTimer: ReturnType<typeof setTimeout>;
  on("edited", () => {
    queueDraft();
    clearResults();
    state.removed = "";
    if (state.review) showTargets();
    // The counts on the screen were made of another graph.
    if (state.previewGraph && state.notice && graphKey() !== state.previewGraph) state.notice = t("stale");
  });
  on("removed", (said: string) => {
    state.removed = said;
    clearTimeout(removedTimer);
    removedTimer = setTimeout(() => { state.removed = ""; redraw(); }, 6000);
    redraw();
  });
  on("amended", queueDraft);
  on("undone", () => {
    state.removed = "";
    if (state.review) showTargets();
    clearResults();
    queueDraft();
    if (!dirty()) flushDraft();
    if (recovery.view && graphKey() === recovery.view.graph) applyResults(recovery.view.d, "open");
  });
  silent.leaving = () => leaving;
  sendThrough((action, body, signal) => request(action, body, { signal }));
  silent.unsaved = () => !!dirty();
  // Opening the job changes nothing, so what it lost is a read like any other.
  silent.asked = (options) => state.busy && !opening && options?.method === "POST";
  silent.waited = () => clicked;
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
    if (!leaving && unconfirmed()) {
      flushDraft(true);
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

