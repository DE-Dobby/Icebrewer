// The icon view: a job too large to read as cards (studio.html). No page.
import { took } from "../core/took.ts";
import { fill, t } from "../core/i18n.ts";
import { phase, station, type Band, type CardStep, type Progress, type Station } from "./cards.ts";
import { num } from "../core/values.ts";
import { FREE, NH, NW, toView } from "./layout.ts";
import { shortened } from "./names.ts";

export const BANDS: Band[] = ["co", "tr", "sv"];

/** Whether the job is so large that Fit would shrink its names away. The
 * places are the job's own: x along a row, y from row to row. */
export function isLarge(
  spots: { x: number; y: number }[],
  view: { boxWidth: number; boxHeight: number; windowWidth: number; narrow: boolean },
) {
  if (!spots.length) return false;
  const rows = new Map<number, number>();
  for (const s of spots) rows.set(s.y, (rows.get(s.y) || 0) + 1);
  const height = view.windowWidth < 1080 ? 455 : view.boxHeight;
  // As the canvas shows them: the rows from left to right.
  const seen = spots.map(toView);
  const span = (axis: "x" | "y", size: number) =>
    Math.max(...seen.map((s) => s[axis])) - Math.min(...seen.map((s) => s[axis])) + size;
  const scale = Math.min((view.boxWidth - 2 * FREE.side) / span("x", NW), (height - FREE.top - FREE.bottom) / span("y", NH));
  return spots.length > 16 || scale * 14 < 8 || Math.max(0, ...rows.values()) > (view.narrow ? 1 : 4);
}

/** Steps matching the search, an exact name first. */
export function findSteps(steps: Record<string, { n: string }>, search: string) {
  const query = search.toLowerCase(),
    exact = (k: string) => Number(steps[k].n.toLowerCase() === query);
  return Object.keys(steps)
    .filter((k) => (steps[k].n + " · " + k).toLowerCase().includes(query))
    .sort((a, b) => exact(b) - exact(a));
}

export interface OverviewInput {
  steps: Record<string, CardStep & { record?: { duration?: number; title?: string } }>;
  edges: [string, string, string?][];
  bandOf: (key: string) => Band;
  states: Record<string, string | undefined>;
  selected: string | null;
  inspected: string | null;
  search: string;
  narrow: boolean;
  written: (key: string) => boolean;
  starting: boolean;
  live?: { matched: boolean; steps: Record<string, Progress & { title?: string }> };
  /** The full words of a step's card. */
  fullOf: (key: string) => string;
  kind: (type: string) => string;
}

export interface Cell {
  key: string;
  state: string;
  title: string;
  pressed: boolean;
  kind: string;
  /** Null while running, which shows as a dot. */
  station: Station | null;
}

export interface Bench {
  key: string;
  state: string;
  title: string;
  label: string;
  station: Station;
  name: string;
}

export interface Strip {
  band: Band;
  done: number;
  total: number;
  cells: Cell[];
  featured: Bench[];
  /** How many more run than are shown. */
  extra: number;
}

export function overview(o: OverviewInput) {
  const keys = Object.keys(o.steps);
  const executing = !!o.live || o.starting;
  const states: Record<string, string> = Object.create(null);
  for (const k of keys) {
    const s = o.live?.steps[k];
    states[k] = !executing ? o.states[k] || "new" : o.live && !o.live.matched ? "new" : s ? phase(s) : "new";
  }
  const query = o.search.toLowerCase();
  const label = (k: string) => o.steps[k].n + " · " + k;
  const words = (state: string, stopped?: boolean) =>
    stopped ? t("runStopped")
    : state === "ok" ? t("success")
    : state === "running" ? t("running")
    : state === "failed" ? t("failed")
    : state === "waiting" ? t("waiting")
    : state === "no_new_files" ? t("noNewFiles")
    : state === "already" ? t("stepAlreadyDone")
    : state === "blocked" ? t("blockedStep")
    : state === "skipped" ? t("notStarted")
    : "";
  const drawing = (k: string) => {
    const state = states[k],
      step = o.steps[k],
      progress = o.live?.steps[k];
    const published =
      progress && (progress.committed != null || [progress.added, progress.updated, progress.deleted].some((n) => (n ?? 0) > 0));
    const written =
      state === "ok" && step.t === "load" && (o.live ? !!published : !o.starting && o.written(k));
    return station(o.bandOf(k), step.t, written ? "written" : state);
  };
  const chosen = o.live ? o.inspected : o.selected;
  const strips: Strip[] = BANDS.map((band) => {
    const ids = keys.filter((k) => o.bandOf(k) === band);
    const visible = ids.filter((k) => label(k).toLowerCase().includes(query));
    const cells = visible.map((k) => ({
      key: k,
      state: states[k],
      title: label(k) + " · " + o.fullOf(k) + " · " + (words(states[k], (executing ? o.live?.steps[k] : o.steps[k].record)?.stopped) || o.kind(o.steps[k].t)),
      pressed: k === chosen,
      kind: o.steps[k].t,
      station: states[k] === "running" ? null : drawing(k),
    }));
    const active = ids.filter((k) => states[k] === "running");
    const limit = o.narrow ? 1 : 5;
    const featured = active.slice(0, limit);
    if (!active.length)
      featured.push(...visible.filter((k) => states[k] === "failed" || k === chosen || query).slice(0, limit));
    return {
      band,
      done: ids.filter((k) => ["ok", "already"].includes(states[k])).length,
      total: ids.length,
      cells,
      featured: featured.map((k) => ({
        key: k,
        state: states[k],
        title: o.steps[k].n + " · " + o.fullOf(k),
        label: label(k),
        station: drawing(k),
        name: shortened(o.steps[k].n),
      })),
      extra: active.length - active.slice(0, limit).length,
    };
  });
  const matched = !o.live || o.live.matched;
  const waits = keys
    .filter((k) => matched && ["join", "union"].includes(o.steps[k].t) && states[k] === "waiting")
    .flatMap((k) => {
      const needs = o.edges.filter(([a, b]) => b === k && !["ok", "already"].includes(states[a])).map(([a]) => o.steps[a].n);
      if (!needs.length) return [];
      const title = o.steps[k].n + " · " + t("needsSteps") + " " + needs.slice(0, 4).join(", ");
      return [
        needs.length <= 4
          ? { key: k, title, rest: "" }
          : { key: k, title: title + " … (" + num(needs.length) + ")", rest: needs.slice(4).join(", ") },
      ];
    });
  const times = keys
    .map((k) => [k, executing ? o.live?.steps[k] : o.steps[k].record] as const)
    .filter(([, r]) => (r?.duration ?? 0) > 0);
  const longest = times.sort((a, b) => b[1]!.duration! - a[1]!.duration!)[0];
  return {
    strips,
    waits,
    longest: longest
      ? t("longestStep") +
        " · " +
        (longest[1]!.title || o.steps[longest[0]]?.n || longest[0]) +
        " · " +
        (longest[1]!.duration! < 59.5 ? num(longest[1]!.duration!.toFixed(2)) + t("sec") : took(longest[1]!.duration))
      : "",
  };
}

export const otherActive = (count: number) => fill(t("otherActive"), { count: num(count) });
