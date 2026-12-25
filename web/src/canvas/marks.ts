// The one line under a card's name: what the user should know of the step now.
import { t } from "../core/i18n.ts";
import { unwired } from "../core/graph.ts";
import type { Graph } from "../core/types.ts";

export interface Mark {
  text: string;
  tone: "plain" | "good" | "caution" | "bad";
  /** Said in place of the text where that is short of words. */
  label?: string;
}

export function marksOf(graph: Graph): Record<string, Mark> {
  const marks: Record<string, Mark> = Object.create(null);
  for (const key of unwired(graph)) marks[key] = { text: "⚠ " + t("unwired"), tone: "caution", label: t("unwired") };
  return marks;
}
