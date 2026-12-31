// What the page "Table care" says of numbers, times and states.

export const PARTS = ["expire", "compact", "orphans"] as const;
export type Part = (typeof PARTS)[number];

export interface Refusal {
  key: string;
  values: Record<string, string>;
}

export interface Planned {
  count?: number;
  into?: number;
  bytes?: number;
  since?: number | null;
  refused?: Refusal;
}

export interface Facts {
  size: number | null;
  snapshots: number;
  /** Those a reader can see, which the list of tables counts. */
  published?: number;
  files: number | null;
  small: number | null;
  rows: number | null;
}

export interface Preview extends Facts {
  table: string;
  as_of: number;
  days: number;
  status: "need" | "ok" | "skip";
  freeable: number;
  refused: Refusal | null;
  expire: Planned;
  compact: Planned;
  orphans: Planned;
}

export interface Row extends Partial<Omit<Preview, "status">> {
  table: string;
  status: "need" | "ok" | "skip" | "running";
  last?: string;
  error?: string;
}

export interface Made {
  part: Part;
  count?: number;
  into?: number;
  bytes?: number;
  refused?: Refusal;
  error?: string;
}

export interface Job {
  id: string;
  parts: Part[];
  state: "running" | "done" | "stopped" | "failed" | "refused";
  part: Part | null;
  progress: { done: number; total: number } | null;
  done: Made[];
  result: { before: Facts; after: Facts } | null;
  refused: Refusal | null;
  error: string | null;
  preview: Preview | null;
}

export interface History extends Made {
  action: Part;
  time: string;
  status: "done" | "failed";
}

export interface Detail {
  missing?: boolean;
  table: string;
  writers: string[];
  history: History[];
  job: Job | null;
  taken?: boolean;
  preview?: Preview;
  error?: string;
}

/** 299 MB, 1.8 GB, 4 MB: one decimal only below ten. */
export function size(bytes: number | null | undefined, lang: string): string {
  if (bytes == null) return "–";
  let value = bytes,
    unit = 0;
  const units = ["B", "KB", "MB", "GB", "TB"];
  while (value >= 999.5 && unit < units.length - 1) {
    value /= 1000;
    unit++;
  }
  return value.toLocaleString(lang, { maximumFractionDigits: unit && value < 9.95 ? 1 : 0 }) + " " + units[unit];
}

const dayOf = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/** How long ago, in days or more: today, yesterday, 5 days ago, 3 weeks ago. */
export function since(then: Date, lang: string, now = new Date()): string {
  const days = Math.round((dayOf(now) - dayOf(then)) / 86400000);
  const relative = new Intl.RelativeTimeFormat(lang, { numeric: days < 2 ? "auto" : "always" });
  const word =
    days < 14
      ? relative.format(-days, "day")
      : days < 60
        ? relative.format(-Math.floor(days / 7), "week")
        : relative.format(-Math.floor(days / 30), "month");
  return word[0].toLocaleUpperCase(lang) + word.slice(1);
}

export const monthDay = (ms: number, lang: string, now = new Date()) =>
  new Date(ms).toLocaleDateString(lang, {
    year: new Date(ms).getFullYear() === now.getFullYear() ? undefined : "numeric",
    month: "long",
    day: "numeric",
  });

export const clock = (iso: string, lang: string) =>
  monthDay(Date.parse(iso), lang) +
  " " +
  new Date(iso).toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** Whether an action of the preview would do anything. */
export const worth = (planned: Planned | undefined) => !!planned && !planned.refused && !!planned.count;

export interface Tree {
  tables: { table: string; status: string | null; job: string | null; good: string | null }[];
  capped: boolean;
  error?: string;
}

export interface Snapshot {
  id: string;
  time: number;
  rows: number | null;
  /** How many rows it added or took away. */
  change: number | null;
  /** Null where files were only merged. */
  added: number | null;
  updated: number | null;
  deleted: number | null;
  tidied: boolean;
  run_id: string | null;
  job?: string;
  position: string | null;
  run_date?: string;
  current: boolean;
}

export interface CheckResult {
  rule: string;
  columns?: string[];
  ok: boolean;
}

/** Rows of one snapshot, and what of the table was read for them. */
export interface Rows {
  columns: { name: string; type: string }[];
  values: (string | null)[][];
  snapshot: string | null;
  read: number;
  total: number | null;
  /** Null where nothing was filtered or ordered. */
  matched: number | null;
  complete: boolean;
  stopped: "person" | "time" | "rows" | null;
  error?: string;
}

export interface Filter {
  column: string;
  op: "eq" | "contains" | "gt" | "ge" | "lt" | "le" | "null" | "notnull";
  value: string;
}

export interface Sort {
  column: string;
  desc: boolean;
}

export interface Plan {
  snapshot: string;
  tables: { table: string; current: string | null; target: string; rows: number | null; then: number | null; time: number }[];
  missing: string[];
  gone: string[];
  stays: string[];
  positions: { step: string; now: string | null; then: string | null }[];
  /** Tables of the job which came after this point: it is refused. */
  added: { table: string; time: number }[];
  /** The earlier points which work, the oldest first, where this one does not. */
  works: { snapshot: string; time: number }[];
  /** Saved otherwise then than now: the next run asks once how to read on. */
  asks: boolean;
  /** Collect steps which have another name now. */
  renamed: { step: string; was: string }[];
  /** Loads of other jobs which leave too. */
  others: { table: string; job: string | null; time: number; rows: number }[];
  pauses: string[];
  airflow: boolean;
  error?: string;
}

export interface Dropped {
  columns?: string[];
  types?: string[];
  values?: (string | null)[][];
  count?: number;
  too_many?: number;
  error?: string;
}

export interface Version {
  registered: number | null;
  loaded: number | null;
  known: boolean;
}

export interface View {
  missing?: boolean;
  error?: string;
  table: string;
  columns: { name: string; type: string }[];
  values: (string | null)[][];
  rows: number | null;
  snapshots?: Snapshot[];
  /** The present one. */
  snapshot?: string | null;
  total: number;
  /** The tables which are loaded together with this one. */
  partners: string[];
  /** Whether they stand at different batches. */
  apart: boolean;
  version?: Version | null;
  /** The job which loads it, where one does. */
  writer: {
    job: string;
    name: string;
    names: string[];
    last: { run_id: string; started: string; status: string; reason: string | null } | null;
    good: { run_id: string; started: string } | null;
    flow: { key: string; kind: string; name: string; inputs: string[]; table?: string; rules?: { rule: string; columns: string[] }[] }[];
    steps: Record<string, { rows?: number | null; status?: string; outcome?: string | null; checks?: CheckResult[]; account?: { output?: number | null } }>;
  } | null;
}

/** The part of a flow which leads to the table. */
export function leading<Step extends { key: string; inputs: string[]; table?: string }>(flow: Step[], table: string) {
  const byKey = new Map(flow.map(s => [s.key, s]));
  const found = new Set<string>();
  const add = (key: string) => {
    if (found.has(key) || !byKey.has(key)) return;
    found.add(key);
    byKey.get(key)!.inputs.forEach(add);
  };
  flow.filter(s => s.table === table).forEach(s => add(s.key));
  return flow.filter(s => found.has(s.key));
}

/** "+1,102", "−4", "0". */
export const signed = (n: number, text: string) => (n > 0 ? "+" : n < 0 ? "−" : "") + text;
