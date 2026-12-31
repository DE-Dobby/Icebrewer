import { fill, t } from "./i18n.ts";
import { num } from "./values.ts";

/** How long something took: "4.1초", and from a minute on "3분 7초". */
export function took(seconds: number | null | undefined, digits = 2) {
  const s = Math.round(seconds ?? 0);
  if ((seconds ?? 0) < 59.5) return num(seconds, { maximumFractionDigits: digits }) + t("sec");
  return s < 3600
    ? fill(t("tookMinutes"), { m: Math.floor(s / 60), s: s % 60 })
    : fill(t("tookHours"), { h: num(Math.floor(s / 3600)), m: Math.floor(s / 60) % 60 });
}
