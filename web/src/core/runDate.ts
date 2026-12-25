// Run dates, as run-date-dialog.html has them for the editor.
import { readData, send } from "../api/client.ts";
import type { PreviousRun, RunDateRule } from "../api/types.ts";
import { fill, lang, t } from "./i18n.ts";

export interface Rule {
  days_ago: number;
  timezone: string;
}

export const rdShift = (day: string, days: number) =>
  new Date(Date.parse(day + "T00:00:00Z") + days * 86400000).toISOString().slice(0, 10);

export function rdToday(zone?: string) {
  const options: Intl.DateTimeFormatOptions = {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: zone || "UTC",
  };
  let format;
  try {
    format = new Intl.DateTimeFormat("en-CA", options);
  } catch {
    format = new Intl.DateTimeFormat("en-CA", { ...options, timeZone: "UTC" });
  }
  return format.format(new Date());
}

/** The date a run started now would use. */
export const rdDefaultDate = (rule: Rule) => rdShift(rdToday(rule.timezone), -(rule.days_ago || 0));

export const rdRuleOf = (reply: Partial<RunDateRule>): Rule => ({
  days_ago: reply.days_ago ?? 0,
  timezone: reply.timezone || "UTC",
});

export const rdRuleWords = (rule: Rule) =>
  !rule.days_ago
    ? t("rdToday") + " (D-0)"
    : rule.days_ago === 1
      ? t("rdYesterday") + " (D-1)"
      : t("rdDaysAgo", { n: rule.days_ago }) + " (D-" + rule.days_ago + ")";

export const rdShort = (date: string) => date.slice(5);

export const rdWeekday = (date: string) =>
  /^\d{4}-\d\d-\d\d$/.test(date)
    ? new Intl.DateTimeFormat(lang(), { weekday: "long", timeZone: "UTC" }).format(Date.parse(date + "T00:00:00Z"))
    : "";

export function rdWhen(value: string) {
  const then = new Date(value),
    day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((day(new Date()).getTime() - day(then).getTime()) / 86400000);
  const clock = then.toLocaleTimeString(lang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  if (days === 0 || days === 1)
    return new Intl.RelativeTimeFormat(lang(), { numeric: "auto" }).format(-days, "day") + " " + clock;
  return then.toLocaleDateString(lang(), { month: "numeric", day: "numeric" }) + " " + clock;
}

/** previous is the reply's run for a date. Only a date that was loaded is named. */
export function rdLoadedText(date: string, previous: PreviousRun | null | undefined, modes: string[] = []) {
  if (!previous || !["success", "done", "partial"].includes(previous.status)) return "";
  let text = fill(previous.status === "partial" ? t("rdPartly") : t("rdLoaded"), {
    date: rdShort(date),
    when: rdWhen(previous.at),
  });
  if (modes.length && modes.every(mode => mode === "replace_date")) text += " " + t("rdWillReplace");
  else if (modes.includes("append")) text += " " + t("rdWillAppend");
  return text;
}

/** The reply about one date of a job: null when there is none to give, undefined
 * when the answer was lost, so that it is asked again. */
export async function rdPrevious(job: unknown, date: string) {
  try {
    const response = await send("revision", { job, date });
    return (await readData<{ run_date?: { previous?: PreviousRun } }>(response)).run_date?.previous ?? null;
  } catch {
    return undefined;
  }
}

export const rdShellWord = (word: string) =>
  /^[\w./:-]+$/.test(word) ? word : "'" + word.replaceAll("'", "'\\''") + "'";
