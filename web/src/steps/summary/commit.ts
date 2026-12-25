import { sumSettings } from "./model.ts";
import type { Step } from "../../core/types";
import { opened } from "./state.ts";

// Writes the rows to the settings. Returning to what was opened restores its text.
export function commit(n: Step) {
  const build = n.build, from = build.from;
  const same = (rows: any) =>
    JSON.stringify([rows.text, rows.groups, rows.calcs], (k, v) => (k === "auto" || k === "was" ? undefined : v));
  if (from && same(build) === same(from.state)) {
    n.c[0][1] = from.group;
    n.c[1][1] = from.metrics;
    n.groupMap = from.groupMap;
    n.metricMap = from.metricMap;
    opened.set(n, from);
    delete n.build;
  } else {
    const made = sumSettings(build);
    n.c[0][1] = made.group!;
    n.c[1][1] = made.metrics;
    n.groupMap = made.groupMap;
    n.metricMap = made.metricMap;
  }
}
