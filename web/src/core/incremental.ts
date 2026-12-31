// How far a source which reads only changed rows has read, in words.
import { lang } from "./i18n.ts";
import { num } from "./values.ts";

/** The mark: a number, a date, or a time. A zoned time is shown in the time of
 * this computer, another one as the database wrote it. */
export function markText(value: string, type: string | null) {
  if (type === "int") return num(value);
  const zoned = type === "zoned";
  const [, y, m, d, hour, minute] = /^(\d{4})-(\d\d)-(\d\d)(?:T(\d\d):(\d\d))?/.exec(value) || [];
  if (!y) return value;
  const at = zoned ? new Date(value.replace(/(\.\d{3})\d+/, "$1")) : new Date(Date.UTC(+y, +m - 1, +d, +(hour || 0), +(minute || 0)));
  const year = zoned ? at.getFullYear() : at.getUTCFullYear();
  return new Intl.DateTimeFormat(lang() || "en", {
    ...(year !== new Date().getFullYear() && { year: "numeric" }),
    month: "long", day: "numeric",
    ...(type !== "date" && { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }),
    ...(!zoned && { timeZone: "UTC" }),
  }).format(at);
}

/** An overlap in the largest unit which counts it whole. */
export function lengthText(seconds: number) {
  const [unit, size] = ([["day", 86400], ["hour", 3600], ["minute", 60], ["second", 1]] as const).find(([, s]) => seconds % s === 0)!;
  return new Intl.NumberFormat(lang() || "en", { style: "unit", unit, unitDisplay: "long" }).format(seconds / size);
}

/** Whether the whole name says when a row was changed. By another column only
 * new rows are found: what changes in old rows later is not read. */
export const saysWhenChanged = (column: string) =>
  /^((last)?(updated|modified)(at|on|time|date)?|update(at|on|time|date))$/.test(column.replace(/_/g, "").toLowerCase());
