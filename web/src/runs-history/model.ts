// The days of the run history page and what it says of a run.
import { gapText, type Gap } from "../steps/collect/gap.ts";
import { fill, lang, t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { changeText, rowsText } from "../jobs/model.ts";
import type { RunStatus } from "../api/types.ts";

export interface TableCount {
  table: string;
  committed?: number | null;
  added?: number | null;
  updated?: number | null;
  deleted?: number | null;
  gap?: Gap;
  outcome?: string | null;
  replaced?: { again: number; new: number; removed: number } | null;
}

export interface Run {
  /** Somebody pressed Stop; the tables which it had loaded before. */
  stopped?: boolean;
  stopped_loaded?: string[];
  job: string;
  name: string;
  run_id: string;
  started: string;
  status: RunStatus;
  run_date?: string | null;
  duration?: number | null;
  tables: TableCount[];
  tables_loaded: number;
  tables_total: number;
  /** The step which failed. */
  step?: string;
  reason?: string;
  retry?: unknown;
}

export interface Week {
  days: { total: number; attention: number }[];
  runs: Run[];
  more: number;
  choices: { id: string; name: string }[];
  first: string | null;
  latest: string | null;
  any: boolean;
  error?: string;
}

const two = (n: number) => String(n).padStart(2, "0");
/** A day of the screen's time zone, "2026-12-28". */
export const dayKey = (d: Date) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;

export function dayOf(key: string | null): Date | null {
  const found = /^(\d{4})-(\d\d)-(\d\d)$/.exec(key ?? "");
  if (!found) return null;
  const day = new Date(Number(found[1]), Number(found[2]) - 1, Number(found[3]));
  return dayKey(day) === key ? day : null;
}

export const addDays = (day: Date, n: number) => new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);

/** The seven days which hold ``day``: weeks end with today and go back from it.
 * A day after today is today. */
export function weekOf(day: Date, today: Date) {
  const midnight = addDays(today, 0);
  const back = Math.max(0, Math.round((midnight.getTime() - addDays(day, 0).getTime()) / 86400000));
  const end = addDays(midnight, -7 * Math.floor(back / 7));
  const days = Array.from({ length: 7 }, (_, i) => addDays(end, i - 6));
  return {
    days,
    at: 6 - (back % 7),
    /** The moments at which the days begin and the last one ends. */
    edges: [...days, addDays(end, 1)].map(d => d.toISOString()),
  };
}

export const bad = (status: string) => ["failed", "partial", "interrupted", "not_run", "stopped"].includes(status);

/** A gap as the history says it: an older run's may have been built anew since. */
export const gapSaid = (gap: Gap, table: string) =>
  gap.rebuilt ? fill(t("gapRebuilt"), { table }) : gapText(gap, table);

/** One line of what a run did. */
/** A table which a run with an empty result left without rows. */
export const emptiedTable = (x: { committed?: number | null; deleted?: number | null }) => x.committed === 0 && Number(x.deleted) > 0;

export function happened(run: Run): string {
  // Said with every run until the table is built anew.
  const gaps = run.tables.filter((x) => x.gap).map((x) => gapSaid(x.gap!, x.table));
  if (gaps.length) return [...gaps, run.reason ?? ""].filter(Boolean).join(" ");
  if (run.reason) return run.reason;
  if (run.status === "running")
    return run.tables_total ? t("loadedSummary", { loaded: num(run.tables_loaded), total: num(run.tables_total) }) : "";
  if (run.status !== "success") return "";
  const emptied = run.tables.filter(emptiedTable);
  if (emptied.length) return emptied.map((x) => x.table + " · " + t("listEmptied", { count: rowsText(x.deleted!) })).join(", ");
  const loaded = run.tables.filter(x => x.committed != null && x.outcome !== "unchanged");
  if (!loaded.length) return t("historySame");
  const said = (x: TableCount) => changeText(x) || rowsText(x.committed!);
  if (loaded.length === 1) return loaded[0].table + " · " + said(loaded[0]);
  return t("historyTables", { count: num(loaded.length) }) + " · " + loaded.map(x => x.table + " " + said(x)).join(", ");
}

/** "10:20", in the 24 hour clock of the whole page. */
export const clockOf = (iso: string) =>
  new Date(iso).toLocaleTimeString(lang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

export const monthDayOf = (d: Date) => d.toLocaleDateString(lang(), { month: "long", day: "numeric" });

export interface RecordStep {
  /** How many columns it gave; older records do not say. */
  columns?: number | null;
  blocked_by?: string;
  account?: { output?: number | null; unused_date?: string };
  status?: string;
  outcome?: string | null;
  title?: string;
  table?: string;
  rows?: number | null;
  committed?: number | null;
  lineage?: unknown[];
  duration?: number;
  error?: string | null;
  reason?: string;
  added?: number | null;
  updated?: number | null;
  deleted?: number | null;
  gap?: Gap;
}

/** The rows a step gave. A final check counts the whole staged table besides. */
export const stepRows = (s: RecordStep | undefined) =>
  !s ? null : (s.lineage?.length ? s.rows : (s.account?.output ?? s.rows)) ?? null;

/** Whether the run never got as far as this step. */
export const notReached = (s: RecordStep | undefined) =>
  !s || s.status === "blocked" || (s.status === "skipped" && s.outcome !== "already_loaded" && s.outcome !== "no_new_files") || s.status === "waiting";
