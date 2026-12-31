import { cardOf } from "./model.ts";
// The run date rule in words, and which steps cannot run without it. A port of
// run-date-dialog.html and the first part of run-date.html.
import { fill, lang, t } from "./i18n.ts";
import { readData, request } from "./server.ts";
import { serialize, state } from "./store.ts";
import { shifted } from "./run.ts";
import type { RunDate } from "./types.ts";

export const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
export const days = (): RunDate => ({ days_ago: 1, timezone: browserZone() });
/** What the steps show while the job has no run date yet. */
export const rule = () => state.runDate || days();
export const day = () => shifted(rule());
export const short = (date: string) => date.slice(5);
export const ruleWords = (r: RunDate) =>
  !r.days_ago ? t("rdToday") + " (D-0)" : r.days_ago === 1 ? t("rdYesterday") + " (D-1)" : fill(t("rdDaysAgo"), { n: r.days_ago }) + " (D-" + r.days_ago + ")";
export const weekday = (date: string) =>
  /^\d{4}-\d\d-\d\d$/.test(date) ? new Intl.DateTimeFormat(lang(), { weekday: "long", timeZone: "UTC" }).format(Date.parse(date + "T00:00:00Z")) : "";
function when(value: string) {
  const then = new Date(value), dayOf = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const ago = Math.round((dayOf(new Date()) - dayOf(then)) / 86400000);
  const clock = then.toLocaleTimeString(lang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  if (ago === 0 || ago === 1) return new Intl.RelativeTimeFormat(lang(), { numeric: "auto" }).format(-ago, "day") + " " + clock;
  return then.toLocaleDateString(lang(), { month: "numeric", day: "numeric" }) + " " + clock;
}
/** previous is the reply's run for a date. Only a date that was loaded is named. */
export function loadedText(date: string, previous: any, modes: string[] = []) {
  if (!previous || !["success", "done", "partial"].includes(previous.status)) return "";
  let text = fill(previous.status === "partial" ? t("rdPartly") : t("rdLoaded"), { date: short(date), when: when(previous.at) });
  if (modes.length && modes.every((mode) => mode === "replace_date")) text += " " + t("rdWillReplace");
  else if (modes.includes("append")) text += " " + t("rdWillAppend");
  return text;
}
export const loadModes = () => Object.values(state.N).filter((n) => n.t === "load").map((n) => n.c[1][1]);
/** undefined when the answer was lost, so that it is asked again. */
export async function previous(date: string) {
  try {
    return (await readData(await request("revision", { job: state.job, date, run_date: state.runDate }))).run_date?.previous ?? null;
  } catch {
    return undefined;
  }
}
export const hasPath = (path: string) => path.includes("{run_date");
// Text in quotes or comments does not count.
export function uses(value: unknown): boolean {
  if (typeof value === "string")
    return hasPath(value) || /\$run_date(?![\w])/.test(value.replace(/--[^\n]*|\/\*[\s\S]*?\*\/|'(?:[^']|'')*'|"(?:[^"]|"")*"/g, " "));
  return !!value && typeof value === "object" && Object.values(value).some(uses);
}
export const users = () =>
  Object.entries<any>(serialize(true)).filter(([, s]) => {
    if (s.mode === "replace_date" || (s.type === "database" && s.date_column)) return true;
    const { name, build, ...rest } = s;
    return uses(rest);
  }).map(([k]) => state.N[cardOf(state.N, k)].n);
/** A date already in the name is replaced, then a *, else it goes before the ending. */
export function put(path: string, caret: number | null) {
  if (/\d{4}-\d\d-\d\d/.test(path)) return path.replace(/\d{4}-\d\d-\d\d(?!.*\d{4}-\d\d-\d\d)/, "{run_date}");
  const packed = /(?<!\d)20\d\d(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)/;
  if (packed.test(path)) return path.replace(packed, "{run_date:%Y%m%d}");
  if (caret != null) return path.slice(0, caret) + "{run_date}" + path.slice(caret);
  if (/\*(?=[^/*]*$)/.test(path)) return path.replace(/\*(?=[^/*]*$)/, "{run_date}");
  // The ending with its compression, so that the name stays of its kind.
  const [, stem, ending] = path.match(/^(.*?)(\.[a-z0-9]+(?:\.(?:gz|zst|bz2|xz))?)?$/i)!;
  return stem + (!stem || stem.endsWith("/") ? "" : "_") + "{run_date}" + (ending || "");
}
