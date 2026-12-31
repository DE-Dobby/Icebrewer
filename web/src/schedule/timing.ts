// Times and timings in words.
import { lang, t } from "../core/i18n.ts";
import type { Halt, Timing } from "./api.ts";

export type Kind = "every" | "daily" | "weekdays" | "cron";

/** The kind and the value of an entry's timing, as the list gives it: "daily 03:00 Asia/Seoul". */
export function parts(timing: string): [Kind, string] {
  const [kind, ...rest] = timing.split(" ");
  return [kind as Kind, (kind === "every" ? rest : rest.slice(0, -1)).join(" ")];
}

/** A cron line which says days of the week and one time, as the form writes it:
 * "0 3 * * 1,3,5". Sunday is 0. Null for every other line. */
export function weekly(line: string) {
  const found = /^(\d{1,2}) (\d{1,2}) \* \* ([0-7](?:,[0-7])*)$/.exec(line.trim().replace(/\s+/g, " "));
  if (!found || +found[1]! > 59 || +found[2]! > 23) return null;
  const two = (n: string) => n.padStart(2, "0");
  const days = [...new Set(found[3]!.split(",").map((d) => +d % 7))].sort((a, b) => a - b);
  return { time: two(found[2]!) + ":" + two(found[1]!), days };
}

/** Monday first, as a week is read. */
export const WEEK = [1, 2, 3, 4, 5, 6, 0];
export const dayName = (day: number, width: "short" | "long" = "short") =>
  new Intl.DateTimeFormat(lang(), { weekday: width, timeZone: "UTC" }).format(Date.UTC(2023, 0, 1 + day));
export const isWeekdays = (days: number[]) => days.join() === "1,2,3,4,5";

export function words(kind: Kind, value: string): string {
  if (kind === "cron") {
    const week = weekly(value);
    if (week && week.days.length === 7) return words("daily", week.time);
    if (week && isWeekdays(week.days)) return words("weekdays", week.time);
    if (week) return WEEK.filter((d) => week.days.includes(d)).map((d) => dayName(d)).join("·") + " " + week.time;
  }
  if (kind === "every") {
    const n = value.slice(0, -1);
    return t(value.endsWith("h") ? "schedEveryHours" : "schedEveryMinutes", { n });
  }
  if (kind === "daily") return t("schedDailyAt", { time: value });
  if (kind === "weekdays") return t("schedWeekdaysAt", { time: value });
  return "cron " + value;
}

export const timingWords = (timing: string) => words(...parts(timing));
export const timingOf = (timing: Timing) => words(...(Object.entries(timing)[0] as [Kind, string]));

const clock = (zone?: string | null) => new Intl.DateTimeFormat("en-CA", {
  timeZone: zone || undefined, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function read(at: Date, zone?: string | null) {
  const got = Object.fromEntries(clock(zone).formatToParts(at).map((p) => [p.type, p.value]));
  return { day: Date.UTC(+got.year, +got.month - 1, +got.day) / 86400000, month: +got.month, date: +got.day, time: got.hour + ":" + got.minute };
}

/** "오늘 19:15", "내일 03:00", else "12/26 09:00", in the time zone of the file. */
export function moment(iso: string, zone?: string | null, now = new Date()) {
  const at = read(new Date(iso), zone), away = at.day - read(now, zone).day;
  const day = Math.abs(away) <= 1
    ? new Intl.RelativeTimeFormat(lang(), { numeric: "auto" }).format(away, "day")
    : at.month + "/" + at.date;
  return day + " " + at.time;
}

/** A time to come, with its day of the week where it is not today or near:
 * "금 1/1 03:00". */
export function dated(iso: string, zone?: string | null, now = new Date()) {
  const said = moment(iso, zone, now);
  return /^\d/.test(said) ? dayName(new Date(read(new Date(iso), zone).day * 86400000).getUTCDay()) + " " + said : said;
}

/** "8분 뒤", "8시간 뒤". */
export function until(iso: string, now = new Date()) {
  const minutes = Math.max(0, Math.round((new Date(iso).getTime() - now.getTime()) / 60000));
  const f = new Intl.RelativeTimeFormat(lang(), { numeric: "always" });
  if (!minutes) return t("schedUnderMinute");
  if (minutes < 60) return f.format(minutes, "minute");
  if (minutes < 48 * 60) return f.format(Math.round(minutes / 60), "hour");
  return f.format(Math.round(minutes / 1440), "day");
}

/** How long something has gone on: "1시간 29분". */
export function lasted(iso: string, now = new Date()) {
  const minutes = Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 60000));
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return h ? t("schedHoursMinutes", { h, m }) : t("schedMinutes", { m });
}

/** Days which follow each other are said as one: "12/27~29". */
export function days(dates: string[]) {
  const runs: [string, string][] = [];
  for (const d of [...dates].sort()) {
    const last = runs.at(-1);
    if (last && Date.parse(d) - Date.parse(last[1]) === 86400000) last[1] = d;
    else runs.push([d, d]);
  }
  const short = (d: string) => +d.slice(5, 7) + "/" + +d.slice(8, 10);
  return runs.map(([a, b]) => (a === b ? short(a) : short(a) + "~" + (a.slice(0, 7) === b.slice(0, 7) ? +b.slice(8, 10) : short(b)))).join(", ");
}

/** The one word of why a schedule does not run, the same on every screen. */
export function haltWord(halt: Halt) {
  if (halt.kind === "paused") {
    if (halt.code === "schedulePausedByYou") return t("schedPaused");
    return t(halt.code === "scheduleFailed" ? "schedStoppedItself" : "schedStoppedOther");
  }
  if (halt.kind === "held") return t("schedHeld");
  if (halt.kind === "broken") return t("schedStopped");
  return t(halt.kind === "off" ? "schedOffHere" : "schedNotWaking");
}

/** The sentence under the word, where there is more to say. */
export function haltWhy(halt: Halt) {
  if (halt.kind === "paused") return halt.code === "schedulePausedByYou" ? t("schedYouPaused") : halt.text;
  return halt.kind === "held" ? t("schedHeldWhy") : undefined;
}
