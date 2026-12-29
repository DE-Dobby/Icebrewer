// What the Python step asks of the server and keeps while the page is open: the
// text of each code file, whether Python is switched on and the last tries.
// Nothing here runs code except run(), which a press starts.
import { codeFiles } from "../../core/code-files";
import { fill, t } from "../../core/i18n";
import { onStale, readData, request } from "../../core/server";
import { emit, redraw, serialize, state } from "../../core/store";
import type { Setting } from "./logic";

export type Buffer = {
  code: string;
  text: string;
  /** The text of the file, null where there is none yet. */
  saved: string | null;
  sha: string | null;
  loaded: boolean;
  loading?: boolean;
  stale?: boolean;
  touched?: boolean;
  problem?: string;
  saving?: boolean;
  spec?: Spec;
  specFor?: string;
  /** The text whose reading got no answer. */
  lostFor?: string;
};
export type Spec = { inputs?: string[]; any_inputs?: boolean; settings?: Setting[]; run_date?: boolean; error?: string; line?: number };
export type CodeFile = { path: string; lines: number; sha256: string; approved: boolean; jobs: string[] };
export type Consent = {
  enabled?: boolean; interpreter?: string; venv?: boolean; version?: string; files?: CodeFile[];
  problems?: string[]; packages?: { name: string; installed: boolean; command?: string }[]; error?: string; lost?: boolean;
};
export type Column = { name: string; type: string };
export type Outcome = {
  error?: string; line?: number; file?: string; error_file?: string; returned?: string; missing_column?: string; type?: string; output?: string; locals?: Record<string, unknown>; missing?: string;
  not_allowed?: boolean; files?: string[]; stopped?: boolean; lost?: boolean; partial?: boolean; columns?: Column[]; rows?: Record<string, unknown>[];
  row_count?: number; notes?: string[]; tallies?: Record<string, import("../../code/tally").Tally>; inputs?: { name: string; rows: number; columns: Column[] }[];
};
export type Try = { id: string; signature: string; running: boolean; seconds?: number; data?: Outcome; after?: string };

export const python = async <T,>(body: Record<string, unknown>): Promise<T> => {
  try {
    return await readData<T>(await request("python", { job: state.job, ...body }));
  } catch (e) {
    // No answer at all, which another try may get.
    return { error: (e as Error).message, lost: true } as T;
  }
};
const doc = () => ({ steps: serialize(), run_date: state.runDate });

export const buffers = new Map<string, Buffer>();
export const tries = new Map<string, Try>();
export const dirty = (buffer: Buffer) => buffer.loaded && buffer.text !== buffer.saved;

export async function read(buffer: Buffer) {
  buffer.loading = true;
  buffer.stale = false;
  const answer = await python<{ text: string | null; sha256: string | null; error?: string }>({ op: "read", code: buffer.code });
  buffer.loading = false;
  buffer.problem = answer.error;
  if (!answer.error) {
    // Typing since it was asked is not written over.
    const keep = dirty(buffer) && buffer.touched;
    if (answer.text !== null) {
      if (!keep) buffer.text = answer.text;
      if (!keep || answer.text === buffer.saved) Object.assign(buffer, { saved: answer.text, sha: answer.sha256 });
    } else Object.assign(buffer, { saved: null, sha: null });
    buffer.loaded = true;
  }
  redraw();
}

/** The text of a code file, read once and again after it may have changed. */
export function bufferOf(code: string, first: () => string) {
  let buffer = buffers.get(code);
  if (!buffer) buffers.set(code, (buffer = { code, text: "", saved: null, sha: null, loaded: false }));
  if ((!buffer.loaded && !buffer.problem && !buffer.loading) || (buffer.stale && !buffer.loading)) void read(buffer);
  if (buffer.loaded && buffer.saved === null && !buffer.touched) buffer.text = first();
  return buffer;
}

const writing = new WeakMap<Buffer, Promise<void>>();
export function save(buffer: Buffer): Promise<void> {
  // A second asker waits for the write which is on its way.
  let now = writing.get(buffer);
  if (!now) {
    if (!dirty(buffer)) return Promise.resolve();
    now = write(buffer).finally(() => writing.delete(buffer));
    writing.set(buffer, now);
  }
  return now;
}

async function write(buffer: Buffer) {
  buffer.saving = true;
  buffer.problem = undefined;
  redraw();
  const text = buffer.text;
  const answer = await python<{ sha256?: string; error?: string }>({ op: "save", code: buffer.code, text, sha256: buffer.sha });
  buffer.saving = false;
  if (answer.error) buffer.problem = answer.error;
  else {
    Object.assign(buffer, { saved: text, sha: answer.sha256 });
    // What ran was the file as it was.
    emit("typed", "written");
  }
  forget();
  redraw();
}

/** The code files the steps of the job name, as far as they were read. */
function named() {
  const codes = Object.values(serialize()).filter((s) => s.type === "python").map((s) => s.code as string);
  return [...new Set(codes)].map((code) => buffers.get(code)).filter((b): b is Buffer => !!b);
}

codeFiles.dirty = () => named().some(dirty);
codeFiles.unsaved = (code) => {
  const buffer = buffers.get(code);
  return !!buffer && dirty(buffer);
};
/** Puts a file back as ``then`` had it, or else as it is on the disk. */
function back(code: string, then: Pick<Buffer, "text" | "sha" | "touched"> | null) {
  const buffer = buffers.get(code);
  // A file on its way to the disk is as good as saved.
  if (!buffer?.loaded || buffer.saving) return;
  const same = then && then.sha === buffer.sha;
  const text = same ? then.text : buffer.saved ?? "";
  // Nothing typed and nothing saved: what the last run said holds as it is.
  if (text === buffer.text && (!then || same)) return;
  Object.assign(buffer, { text, touched: same ? then.touched : false });
  emit("typed");
}
codeFiles.takeBack = (code) => back(code, null);
codeFiles.typed = (code) => buffers.get(code)?.text ?? "";
codeFiles.hold = (code) => {
  const held = buffers.get(code);
  const then = held?.loaded ? { text: held.text, sha: held.sha, touched: held.touched } : null;
  return () => back(code, then);
};
codeFiles.discard = () => buffers.forEach((buffer) => (buffer.touched = false));
codeFiles.write = async (beforeRun) => {
  const changed: string[] = [];
  for (const buffer of named()) {
    if (dirty(buffer)) {
      await save(buffer);
      if (buffer.problem) return fill(t("pyNotWritten"), { file: buffer.code, reason: buffer.problem });
    } else if (beforeRun && buffer.loaded && buffer.saved !== null) {
      // A run takes the file, so another's change is shown before it, not after.
      const sha = buffer.sha;
      await read(buffer);
      if (buffer.problem) return fill(t("pyNotWritten"), { file: buffer.code, reason: buffer.problem });
      if (buffer.sha !== sha) changed.push(buffer.code);
    }
  }
  return changed.length ? fill(t("pyChangedOutside"), { file: changed.join(", ") }) : "";
};

/** Takes the file as it is on disk, in place of what was typed. */
export function reload(buffer: Buffer) {
  Object.assign(buffer, { loaded: false, touched: false, text: "", saved: null, sha: null, problem: undefined });
  void read(buffer);
  emit("typed");
}

let consentNow: { key: string; data?: Consent } | undefined;
const forget = () => void (consentNow = undefined);
/** Asks again whether Python may run, after no answer came. */
export function askAgain() {
  forget();
  redraw();
}
export function consent(): Consent | undefined {
  const steps = serialize();
  const key = JSON.stringify([state.job, Object.values(steps).filter((s) => s.type === "python").map((s) => s.code)]);
  if (consentNow?.key !== key) {
    const next: { key: string; data?: Consent } = { key, data: consentNow?.data };
    consentNow = next;
    python<Consent>({ op: "state", doc: doc() }).then((data) => {
      if (consentNow !== next) return;
      next.data = data;
      redraw();
    });
  }
  return consentNow.data;
}

/** Changes what may run, then reads the state again. Answers an error, if any. */
export async function change(body: Record<string, unknown>) {
  const answer = await python<{ error?: string }>(body);
  forget();
  redraw();
  return answer.error;
}

/** Which run of the step is known of, to tell whether one came after a try. */
export const lastRun = (step: string) => (state.N[step]?.record as { started?: string } | undefined)?.started;

export async function run(step: string, buffer: Buffer, signature: string, sample: number | null) {
  if (tries.get(step)?.running) return;
  const next: Try = { id: Math.random().toString(36).slice(2), signature, running: true, after: lastRun(step) };
  tries.set(step, next);
  redraw();
  const started = performance.now();
  const data = await python<Outcome>({ op: "try", id: next.id, step, doc: doc(), text: buffer.text, sample });
  // An answer to a try which another has replaced says nothing.
  if (tries.get(step) !== next) return;
  // Kept with the answer: the choice on the screen can change after it.
  data.partial = sample !== null;
  Object.assign(next, { running: false, data, seconds: (performance.now() - started) / 1000 });
  if (data.not_allowed) forget();
  redraw();
}

export function stop(step: string) {
  const now = tries.get(step);
  if (now?.running) void python({ op: "stop", id: now.id });
}

// Files, packages and what is allowed may have changed elsewhere.
onStale(() => {
  forget();
  for (const buffer of buffers.values()) {
    if (buffer.problem && !buffer.loaded) buffer.problem = undefined;
    else if (!dirty(buffer) || !buffer.touched) buffer.stale = true;
  }
});
if (typeof addEventListener === "function") {
  // Switched on in the question before a run.
  addEventListener("icebrewer-python", () => {
    forget();
    redraw();
  });
  addEventListener("beforeunload", (e) => {
    if ([...buffers.values()].some((b) => b.touched && dirty(b))) {
      e.preventDefault();
      e.returnValue = t("pyUnsavedLeave");
    }
  });
  // Code which is being tried ends with the page.
  addEventListener("pagehide", () => {
    for (const now of tries.values())
      if (now.running) void fetch("/python", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: "stop", id: now.id }) });
  });
}
