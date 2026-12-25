// Requests of the editor: replies keyed by names of the user, the sentences for
// a silent server and for engine errors, and a read which has to wait its turn.
import { fill, t } from "./i18n.ts";
import { state } from "./store.ts";
import { parseData } from "./values.ts";

// Engine errors name steps by key and line, and the duplicate-key one shows SQL.
// The screen says the same in its own words. duplicated: message -> key columns.
const duplicated = new Map<string, string[]>();
export function screenError(text: any): any {
  if (typeof text !== "string") return text;
  const { N } = state;
  text = text.replace(/\b(?:collect|transform|serve)\.([^:\n]+?) \(line \d+\)/g, (_, name) =>
    N[name]?.n ?? Object.values(N).find((n) => n.c?.[0]?.[1] === name)?.n ?? name);
  const [head, tail] = t("upsertBatch").split("{keys}");
  const at = text.indexOf(head), end = text.indexOf(tail.slice(0, 12), at + head.length);
  if (at < 0 || end < 0) return text;
  const rows = text.slice(at + head.length, end);
  const found = [...rows.matchAll(/'([^']+)': ('[^']*'|[^,}]+)/g)];
  if (!found.length) return text;
  const columns = [...new Set(found.map((m) => m[1] as string))];
  const examples = [...rows.matchAll(/\{([^}]*)\}/g)].map((row) =>
    [...row[1].matchAll(/'[^']+': ('[^']*'|[^,}]+)/g)].map((m) => m[1]).join(" · "));
  const said = fill(t("dupScreen"), { columns: columns.join(", "), examples: examples.join(", ") });
  duplicated.set(said, columns);
  return text.slice(0, at) + said;
}
/** The key columns of the duplicate-key sentence inside this message, if any. */
export const repeatedKey = (text: unknown) => [...duplicated].find(([said]) => String(text ?? "").includes(said))?.[1];

// The browser's own "Failed to fetch" says neither what happened nor what helps.
// The next request sent after the lost one which gets through takes the sentence
// away. An answer to an earlier request says nothing about the server since.
// Two losses hold it longer. A Save or Run which was lost did not happen, so only
// an answer to something else the reader asks for takes it. A read which a button
// waited for takes a press made after it: a check which runs by itself must not
// hide that nothing was done.
export const silent = {
  show: (_sentence: string) => {},
  clear: (_sentence: string) => {},
  shows: (_sentence: string) => true,
  unsaved: () => false,
  asked: (_options?: RequestInit) => false,
  waited: () => false,
  presses: () => 0,
  leaving: () => false,
};
/** Sent by the editor itself, also while a run is on: never what was asked. */
const checks = ["progress", "busy"];
let said = "", sent = 0, lost = 0;
/** "failed" for a lost action, or the presses there were when a button lost its read. */
let held: "failed" | number | null = null;
export async function request(route: string, body: unknown, options: RequestInit = {}) {
  const init: RequestInit = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), ...options };
  const number = ++sent, presses = silent.presses(), own = checks.includes(route);
  const asked = !own && silent.asked(init), waited = !own && silent.waited();
  let response: Response;
  try {
    response = await fetch("/" + route, init);
  } catch (e: any) {
    if (e.name !== "TypeError" || silent.leaving()) throw e;
    const sentence = t("serverDown") + (silent.unsaved() ? " " + t("serverDownEdits") : "");
    // A hold ends with its sentence: something else may have been said since.
    if (!said || !silent.shows(said)) held = null;
    if (asked) held = "failed";
    else if (held !== "failed") {
      if (waited) held = silent.presses();
      else if (held !== null && held !== silent.presses()) held = null;
    }
    said = sentence;
    lost = Math.max(lost, number);
    silent.show(sentence);
    throw new TypeError(sentence);
  }
  if (said && number > lost && (asked || held === null || (held !== "failed" && presses > held))) {
    silent.clear(said);
    said = "";
    held = null;
  }
  return response;
}

export async function readData<T = any>(response: Response): Promise<T> {
  const data = parseData<any>(await response.text());
  for (const part of [data, ...Object.values<any>(data?.results || {})])
    for (const key of ["error", "short_error"])
      if (typeof part?.[key] === "string") part[key] = screenError(part[key]);
  return data;
}

const read = async (route: string, body: unknown) => readData(await request(route, body));

// Call when files or tables may have changed. Listeners drop their answers.
const staleListeners = new Set<(tables: boolean) => void>();
/** `tables` is false where no table can have changed: a preview, a save, the window coming back. */
export const onStale = (listener: (tables: boolean) => void) => {
  staleListeners.add(listener);
  return () => void staleListeners.delete(listener);
};
export const stepStale = (tables = true) => staleListeners.forEach((listener) => listener(tables));
// Files and tables may have changed while another window had the person.
if (typeof addEventListener === "function") addEventListener("focus", () => stepStale(false));

// A run has the memory first. A read which has to wait for it answers with a
// sentence, which every editor shows like a failed read and asks again.
let waiting: ReturnType<typeof setInterval> | undefined;
export async function editorRead<T = any>(route: string, body: unknown): Promise<T> {
  // Requests that carry steps carry the run date rule with them.
  if ((body as any)?.steps) body = { run_date: state.runDate, ...(body as object) };
  const data = await read(route, body);
  if (!data?.busy) return data;
  waiting ??= setInterval(async () => {
    const now = await read("busy", {}).catch(() => null);
    if (!now || now.busy) return;
    clearInterval(waiting);
    waiting = undefined;
    stepStale();
  }, 2000);
  return { error: t("stepBusy") } as T;
}
