import { lang, t } from "./i18n.ts";

export { parseData } from "../api/client.ts";

/** A dictionary which may hold any name of a user. */
export function nameMap<V = any>(entries: Iterable<readonly [string, V]>): Record<string, V> {
  const map = Object.create(null);
  for (const [name, value] of entries) map[name] = value;
  return map;
}

/** True while an input method composes. In a React handler pass e.nativeEvent. */
export const composing = (e: any) => e.isComposing || e.keyCode === 229;

/** The one way to print a number Icebrewer computed. */
export function num(n: number | string | null | undefined, options?: Intl.NumberFormatOptions): string {
  if (typeof n === "string") {
    const digits = /^(-?\d+)(\.\d+)?$/.exec(n);
    return digits ? BigInt(digits[1]).toLocaleString(lang()) + (digits[2] || "") : n;
  }
  return n?.toLocaleString(lang(), options) ?? "—";
}

/** Memory which jobs share, counted as computers are sold: 16 GiB is 16GB. */
export function sharedSize(bytes: number) {
  const gb = bytes / 2 ** 30;
  return gb < 1 ? Math.max(1, Math.round(gb * 1024)) + "MB" : gb.toFixed(1).replace(/\.0$/, "") + "GB";
}

export function memorySize(bytes: number) {
  const gb = bytes / 1e9;
  const digits = gb > 0 && gb < 0.01 ? Math.ceil(-Math.log10(gb)) + 1 : 2;
  return num(gb, { minimumFractionDigits: digits, maximumFractionDigits: digits }) + " GB";
}

export function columnKind(type: unknown) {
  const s = String(type);
  if (/^u?int(8|16|32|64)$/.test(s)) return "int";
  if (s === "float" || s === "double") return "float";
  if (s.startsWith("decimal")) return "decimal";
  if (s.startsWith("date")) return "date";
  if (s.startsWith("timestamp[")) return "time";
  if (["string", "large_string", "string_view"].includes(s) || /^dictionary<values=(large_)?string,/.test(s)) return "text";
  return s === "bool" ? "bool" : "other";
}

/** What every screen calls a column type, whichever engine spelled it. */
export function typeName(type: unknown): string {
  const s = String(type ?? "").toLowerCase();
  if (/^(u?int(8|16)|int32|int)$/.test(s)) return t("typeInt");
  if (/^(uint32|u?int64|long)$/.test(s)) return t("typeLong");
  if (/^(float(16|32|64)?|double)$/.test(s)) return t("typeDecimal");
  const exact = s.match(/^decimal(?:32|64|128|256)?(?:\((\d+),\s*(-?\d+)\))?$/);
  if (exact) return t("typeDecimal") + (exact[1] ? `(${exact[1]},${exact[2]})` : "");
  if (/^((large_)?(string|utf8)(_view)?|dictionary<values=(large_)?string,.*)$/.test(s)) return t("typeText");
  if (/^date(32|64)?(\[.*\])?$/.test(s)) return t("typeDate");
  if (s.startsWith("timestamp")) return t("typeTime");
  if (/^bool(ean)?$/.test(s)) return t("typeBool");
  return (type as string) || "—";
}

/** The name of a type with the exact one beside it, and once where both are one word. */
export const exactType = (type: unknown) => (typeName(type).toLowerCase() === String(type).toLowerCase() ? typeName(type) : typeName(type) + " · " + String(type));

export const sqlName = (name: unknown) => '"' + String(name).replaceAll('"', '""') + '"';
// Words which DataFusion reads as something else, somewhere, without quotes.
const sqlWords = new Set("all analyze cluster cube current_date current_time current_timestamp distinct distribute end except exclude exists explain false fetch from group having intersect interval into lateral limit minus not null offset order returning rollup select sort struct top trim true union values view where with".split(" "));
/** Unquoted SQL names are read in lower case. */
export const sqlBare = (name: string) => /^[a-z_][a-z0-9_]*$/.test(name) && !sqlWords.has(name);
export const sqlString = (value: unknown) => "'" + String(value).replaceAll("'", "''") + "'";

/** A value of a row as text. Nested values are JSON: String() throws on them,
 * since replies are read into objects without a prototype. */
export const cellText = (v: unknown) => (v && typeof v === "object" ? JSON.stringify(v) : String(v));
