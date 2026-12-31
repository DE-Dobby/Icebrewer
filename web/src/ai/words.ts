// How the AI screens write values and settings.
import { fill, t } from "../core/i18n.ts";
import { kindText, schema } from "../core/kinds.ts";
import { num } from "../core/values.ts";
import { rowCount } from "../core/outcome.ts";
import { idColumn, numberType } from "./model.ts";
import type { Kind } from "../core/types.ts";

export { rowCount };

export const cell = (value: string | null | undefined, type = "", name = "") =>
  value == null ? ""
    : numberType(type) && !idColumn(name) && Number.isFinite(Number(value)) ? num(Number(value))
    // A month or a day is a moment at midnight: the date says it.
    : type.startsWith("timestamp") ? value.replace(/[T ]00:00:00(\.0+)?$/, "") : value;

// Keys of the file which no settings panel names.
const UNNAMED: Record<string, () => string> = { inputs: () => t("histInputs"), keep: () => t("summaryKeepHead"), take: () => t("columns") };

export function settingLabel(kind: string, name: string) {
  const at = schema[kind as Kind]?.indexOf(name) ?? -1;
  return at > 0 ? kindText(kind as Kind)[2][at - 1][0] : UNNAMED[name]?.() ?? name;
}

export function settingValue(value: unknown): string {
  if (value == null || value === "") return t("aiEmptyValue");
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return Object.entries(value).map(([k, v]) => k + ": " + settingValue(v)).join("\n");
  return String(value);
}

export const kindOfType = (type: string) => (Object.keys(schema) as Kind[]).find((k) => schema[k][0] === type) ?? "sql";

export const said = (key: Parameters<typeof t>[0], values: Record<string, unknown>) => fill(t(key), values);

// The keys are written out: the page is given the words which the code names.
const ONE = {
  aiMadeSteps: "aiMadeStepsOne", aiStepsAdded: "aiStepsAddedOne", aiStepsChanged: "aiStepsChangedOne", aiStepsRemoved: "aiStepsRemovedOne",
  aiRowsOut: "aiRowsOutOne", aiRowsIn: "aiRowsInOne", aiChoices: "aiChoicesOne",
} as const;
export const many = (key: keyof typeof ONE, count: number) => fill(t(count === 1 ? ONE[key] : key), { count: num(count) });
