// Requests of the editor: replies keyed by names of the user, the sentences for
// a silent server and for engine errors, and a read which has to wait its turn.
import { fill, t } from "./i18n.ts";
import { reach } from "./graph.ts";
import { state, untilUsed } from "./store.ts";
import { headers, parseAnswer } from "../api/client.ts";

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
// A request which the page sent by itself and lost is made good by the next one
// sent after it which gets through; an answer to an earlier request says nothing
// about the server since. What a person asked for and lost is never taken back by
// what the page asks by itself. A Save, a Run or another change did not happen, so
// only an answer to something else the person has done takes the sentence away. A
// read which a press waited for takes a press made after it. And while no job is
// open the page holds nothing: the sentence stays until an open is answered.
export const silent = {
  show: (_sentence: string) => {},
  clear: (_sentence: string) => {},
  shows: (_sentence: string) => true,
  unsaved: () => false,
  asked: (_route: string, _body: unknown) => false,
  waited: (_route: string, _body: unknown) => false,
  presses: () => 0,
  leaving: () => false,
};
/** Sent by the editor itself, also while a run is on: never what was asked. */
const checks = ["progress", "busy", "night"];
// The requests of a person are named here: that one is on its way says nothing
// about the others which are sent meanwhile, such as the reads of a panel.
const changes = ["save", "run", "rollback", "line", "retry_stop", "restore", "range_start", "range_stop", "memory"];
/** Whether this request changes something because a person said so. */
export function changing(route: string, body: any) {
  if (route === "python") return body?.op === "save" || body?.op === "enable";
  if (route === "connections") return !!body?.action && body.action !== "list";
  if (route === "budget") return !!Object.keys(body ?? {}).length;
  return changes.includes(route);
}
/** Whether a person waits to see what this request reads. */
export const seeking = (route: string, body: any) =>
  ["export", "search", "answer", "flow"].includes(route) || (route === "python" && body?.op === "try");
let said = "", sent = 0, lost = 0;
/** "failed" for a lost action, "open" for a job which is not open yet, or the
 * presses there were when a button lost its read. */
let held: "failed" | "open" | number | null = null;
export async function request(route: string, body: unknown, options: RequestInit = {}) {
  const init: RequestInit = { method: "POST", headers: headers(), body: JSON.stringify(body), ...options };
  const number = ++sent, presses = silent.presses(), own = checks.includes(route);
  const asked = !own && silent.asked(route, body), waited = !own && silent.waited(route, body);
  let response: Response;
  try {
    response = await fetch("/" + route, init);
  } catch (e: any) {
    if (e.name !== "TypeError" || silent.leaving()) throw e;
    const sentence = t("serverDown") + (silent.unsaved() ? " " + t("serverDownEdits") : "");
    // A hold ends with its sentence: something else may have been said since.
    if (!said || !silent.shows(said)) held = null;
    if (asked) held = "failed";
    else if (route === "open" && !state.revision) held = "open";
    else if (held !== "failed" && held !== "open") {
      if (waited) held = silent.presses();
      else if (held !== null && held !== silent.presses()) held = null;
    }
    said = sentence;
    lost = Math.max(lost, number);
    silent.show(sentence);
    throw new TypeError(sentence);
  }
  const takes = held === "open" ? route === "open" : asked || held === null || (held !== "failed" && presses > held);
  if (said && number > lost && takes) {
    silent.clear(said);
    said = "";
    held = null;
  }
  return response;
}

export async function readData<T = any>(response: Response): Promise<T> {
  const data = parseAnswer<any>(await response.text());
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
/** Whether this read for the chosen step goes to a database, S3 or the server
 * which keeps the tables. */
export function reachesOut(route: string) {
  const tables = ["tables", "table", "vector_table"].includes(route);
  const preview = route === "step" || route === "step_input";
  const source = ["incoming", "schema", "incremental", "part-files", "outline", "page-image", "read-parts"].includes(route);
  if (!(tables || preview || source) || state.sel === null) return false;
  if (state.remoteCatalog) return true;
  if (tables) return false;
  return Object.keys(state.N).some((k) => {
    const n = state.N[k];
    if (k !== state.sel && !reach(state.E, k, state.sel!)) return false;
    // A preview which would read a database is put off by the program itself.
    return (n.t === "db" && !preview) || (n.t === "file" && /^(s3|https?):/i.test(n.c[0][1].trim()));
  });
}

export async function editorRead<T = any>(route: string, body: unknown): Promise<T> {
  // Requests that carry steps carry the run date rule with them.
  if ((body as any)?.steps) body = { run_date: state.runDate, ...(body as object) };
  if (state.looking && reachesOut(route)) await untilUsed();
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
