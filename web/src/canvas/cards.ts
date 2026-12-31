// What a card says and how it looks: at rest, after a preview, while a run
// starts and while it goes on (index.html renderCards, sub, paintProgress;
// panel-done.html frameMarks; studio.html station). No page.
import { took } from "../core/took.ts";
import { fill, t } from "../core/i18n.ts";
import { phaseLabel, rowCount, statusText, wasWritten } from "../core/outcome.ts";
import { num } from "../core/values.ts";

import type { Mark } from "./marks.ts";

export type Band = "co" | "tr" | "sv";

export interface CardStep {
  t: string;
  n: string;
  /** What an empty step shows. */
  s?: string;
  r?: string;
  raw?: string;
  error?: string;
  build?: unknown;
  c: [string, string][];
  rules?: { kind: string; col: string; arg: string }[];
  search?: unknown;
  record?: { short_error?: string; stopped?: boolean; account?: { warnings?: unknown[] } };
}

/** A step of a run, as /progress and /run answer it. */
export interface Progress {
  status: string;
  outcome?: string;
  blocked_by?: string;
  short_error?: string;
  stopped?: boolean;
  error?: string;
  rows?: number | string | null;
  duration?: number;
  committed?: unknown;
  added?: number;
  updated?: number;
  deleted?: number;
}

/** The words of a step's settings, which belong to its panel. */
export interface CardWords {
  kind: (type: string) => string;
  filter: (sql: string) => string;
  tidy: (step: CardStep) => string;
  load: (step: CardStep) => string;
  joined: (step: CardStep) => string;
  stepName: (key: string) => string;
  database: (connection: string) => string | undefined;
  warning: (account: unknown, warning: unknown) => string;
  notes: (account: unknown, key: string) => string[];
}

export function phase(step: Progress): string {
  if (step.outcome === "no_new_files") return "no_new_files";
  if (step.status === "skipped") return step.outcome === "already_loaded" ? "already" : "skipped";
  return step.status === "success" || step.status === "done" ? "ok" : step.status;
}

export const stepReady = (step: Progress | undefined) => !!step && ["ok", "already"].includes(phase(step));

export interface Station {
  band: Band;
  symbol: string;
  box: string;
  style: "working" | "written" | "cross" | "tile";
}

export function station(band: Band, type: string, state: string): Station {
  const [symbol, box, style]: [string, string, Station["style"]] =
    state === "running"
      ? ["art-bear", "-42 -92 84 102", "working"]
      : state === "failed"
          ? ["kind-error", "0 0 16 16", "cross"]
          : ["kind-" + type, "0 0 16 16", state === "written" ? "written" : "tile"];
  return { band, symbol, box, style };
}

export function cardDetail(step: CardStep, key: string, inputs: string[], words: CardWords) {
  const values = step.c.map((f) => f[1]),
    value = values[0] || "";
  let kind = words.kind(step.t),
    detail = value || step.s || "";
  switch (step.t) {
    case "filt":
      if (value) values[0] = detail = words.filter(value);
      break;
    case "cols":
      detail = words.tidy(step);
      values.push(detail);
      break;
    case "file": {
      const ext = value.match(/\.(csv|jsonl?|parquet|avro|orc|tsv|xlsx|pdf|txt)(?:\.(?:gz|zst|bz2|xz))?$/i);
      kind = ext ? ext[1].toUpperCase() : t("cardFile");
      detail =
        value
          .replace(/\{run_date(?::[^}]*)?\}/g, () => t("rdName"))
          .split(/[\\/]/)
          .pop() ||
        step.s ||
        "";
      // A list of endings is long, and says only that documents are read.
      detail = detail.replace(/\*\.\{[a-z0-9,]+\}$/i, () => t("cardDocuments"));
      break;
    }
    case "db":
      kind = ({ postgres: "Postgres", mysql: "MySQL" } as Record<string, string>)[words.database(value) ?? ""] || t("database");
      break;
    case "load":
      kind = t("table");
      detail = words.load(step);
      break;
    case "join":
      detail = words.joined(step);
      break;
    case "union":
      detail = inputs.map(words.stepName).join(", ") || step.s || "";
      break;
    case "embed":
      kind = t("cardEmbed");
      break;
    case "split":
      kind = t("cardSplit");
      detail = fill(t("cardChars"), { count: value });
      break;
    case "chk": {
      const total = values.filter((x) => x !== "").length + (step.rules?.length || 0) + (step.search ? 1 : 0);
      detail = total === 1 ? t("oneRule") : fill(t("rules"), { count: num(total) });
      break;
    }
    case "agg": {
      const sum = values[1].match(/^\s*(?:\w+\s*:\s*)?sum\((\w+)\)\s*$/i);
      kind = sum ? t("cardSum") : kind;
      const metric = sum ? sum[1] : values[1];
      detail = value ? fill(t("cardBy"), { metric, group: value }) : metric;
      break;
    }
    case "sql": {
      // Only abbreviate a single unambiguous SELECT * comparison.
      const simple = value
        .trim()
        .match(/^select\s+\*\s+from\s+\w+\s+where\s+(\w+\s*(?:<=|>=|<>|!=|[=<>])\s*-?\d+(?:\.\d+)?)\s*;?$/i);
      detail = simple ? simple[1] : value.trim() || step.s || "";
      break;
    }
  }
  const full = [kind, ...values.filter(Boolean), ...(step.rules || []).map((r) => [r.kind, r.col, r.arg].join(" "))].join(" · ");
  return { kind, detail, full };
}

export interface CardInput {
  key: string;
  step: CardStep;
  band: Band;
  /** S[key] of the old page. */
  state: string;
  selected: boolean;
  takesInput: boolean;
  hasOutput: boolean;
  /** The keys of the steps which lead here. */
  inputs: string[];
  /** Names of steps by key, for what a card says of another step. */
  nameOf: (key: string) => string | undefined;
  words: CardWords;
  written: boolean;
  /** A run started here which has not told about itself yet. */
  starting: boolean;
  /** A run going on. `steps` is empty of this key when the job differs from it. */
  live?: { matched: boolean; steps: Record<string, Progress>; starting?: boolean };
  /** What is left to set, as a sentence, else empty. */
  unfinished: string;
  changed: boolean;
  mark?: Mark;
  /** The change of rows or columns; `alone` where no count stands before it. */
  change?: (alone: boolean) => string;
}

export interface CardView {
  key: string;
  className: string;
  title: string;
  label: string;
  full: string;
  warning?: string;
  shortcut?: string;
  station: Station;
  name: string;
  kind: string;
  detail: string;
  status: string;
  /** What the step did to the rows or columns of its input. */
  delta: string;
  /** The tone of the mark which the status is. */
  tone?: Mark["tone"];
  unfinished: boolean;
  changed: boolean;
  input: boolean;
  output: "" | "end" | null;
  raw?: string;
  /** While a run goes on. The style colours the status by it. */
  phase?: string;
}

export function cardView(c: CardInput): CardView {
  const { key, step, band, state, live, starting, words, nameOf } = c;
  const account = step.record?.account;
  const info = cardDetail(step, key, c.inputs, words);
  let full = step.t === "load" || step.t === "ice" ? step.c[0][1] || step.n : step.n;
  // A column the table gained is said in its history, not as a warning on the card.
  const shown = (account?.warnings || []).filter((w) => (w as { kind?: string }).kind !== "addedColumns");
  const warnings = [...shown.map((w) => words.warning(account, w)), ...words.notes(account, key)].join(" · ");
  let warned = false;
  if (warnings && !live && !starting) {
    full += " · " + warnings;
    warned = state === "ok";
  }
  let classes = [state, c.selected ? "s" : ""];
  let title = [step.n, full === step.n ? "" : full, info.full, step.record?.short_error].filter(Boolean).join(" · ");
  // A table holds more than one run wrote, so its count says which it is.
  const record = step.record as { committed?: number | null; rows?: number | null; account?: { output?: number | null } } | undefined;
  const part = record?.committed != null && record.committed !== (record.account?.output ?? record.rows);
  // A held table got nothing: the rows the run would have written are not its.
  const held = step.t === "load" && (step.record as { status?: string } | undefined)?.status === "held";
  const said = held ? t("held") : step.t === "load" && step.r && part ? t("cardLastRows").replace("{rows}", () => step.r!) : step.r;
  // A step with nothing new to read was not left out.
  const unrun = (step.record as { outcome?: string } | undefined)?.outcome === "nothing_new" ? t("colNothingNew") : t("notStarted");
  const stateLabel =
    state === "blocked" ? phaseLabel(step.record)
    : state === "already" ? t("stepAlreadyDone")
    : state === "skipped" ? unrun
    : state === "failed" ? step.record?.stopped ? t("runStopped") : t("failed")
    : state === "ok" ? held ? said : t("success") + " " + said
    : "";
  let label = [title, stateLabel].filter(Boolean).join(" · ");
  let status =
    state === "failed" ? step.record?.short_error || step.error?.slice(0, 30) || t("stepIssue")
    : state === "ok" ? said || t("success")
    : state === "skipped" ? unrun
    : state === "blocked" ? t("blockedStep")
    : state === "already" ? t("stepAlreadyDone")
    : state === "no_new_files" ? t("noNewFiles")
    : "";
  let drawing = station(band, step.t, state === "ok" && step.t === "load" && c.written ? "written" : state);
  let unfinished = false;
  let runPhase: string | undefined, mark: Mark | undefined;

  const without = (names: string[]) => classes.filter((name) => !names.includes(name));
  if (live && !starting) {
    const s = live.matched ? live.steps[key] : undefined;
    const now = s ? phase(s) : "new";
    runPhase = now;
    classes = without(["ok", "failed", "skipped", "blocked", "already"]);
    if (["failed", "blocked", "already"].includes(now)) classes.push(now);
    if (s?.status === "running") classes.push("running");
    if (s?.status === "waiting") classes.push("waiting");
    const shown = now === "ok" && step.t === "load" && wasWritten(s) ? "written" : now;
    drawing = station(band, step.t, shown);
    if (warnings) full = step.n;
    warned = false;
    status =
      !s ? ""
      : now === "failed" ? s.short_error || s.error?.slice(0, 30) || t("stepIssue")
      : step.t === "load" && s.status === "held" ? t("held")
      : now === "ok" ? "✓ " + (s.rows == null ? statusText("success") : rowCount(s.rows as number))
      : s.status === "running" ? "● " + took(Math.floor(s.duration || 0))
      : phaseLabel(s);
    const waits = now === "waiting" ? c.inputs : [];
    const waitingFor = waits.filter((a) => !stepReady(live.steps[a]));
    if (waits.length > 1) status = fill(t("waitInputs"), { ready: num(waits.length - waitingFor.length), total: num(waits.length) });
    title = [
      step.n,
      info.full,
      waitingFor.length ? t("needsSteps") + " " + waitingFor.map(nameOf).join(", ") : s?.rows != null ? rowCount(s.rows as number) : "",
    ]
      .filter(Boolean)
      .join(" · ");
    label = [title, status].filter(Boolean).join(" · ");
  } else if (starting) {
    // Nothing from the last run stays readable while this one starts.
    classes = [...without(["ok", "failed", "skipped", "blocked", "already"]), "waiting"];
    drawing = station(band, step.t, "waiting");
    warned = false;
    status = "";
    title = label = step.n;
  } else {
    unfinished = !!c.unfinished && state !== "failed";
    if (unfinished) status = "! " + c.unfinished;
    else if (c.mark && state !== "failed") mark = c.mark;
    if (mark) status = mark.text;
  }
  const changed = !unfinished && c.changed;
  // Beside the row count of a finished step, or by itself where none stands.
  const delta = !live && !starting && !unfinished && !mark && (state === "ok" || !status) ? c.change?.(!status) ?? "" : "";
  if (delta) label += " · " + delta;
  if (!live && !starting)
    label = [label, unfinished ? c.unfinished : "", mark ? mark.label ?? mark.text : "", changed ? t("changedMark") : ""].filter(Boolean).join(" · ");

  return {
    key,
    className: ["n", band, ...classes.filter(Boolean), ...(warned ? ["warned"] : []), ...(mark ? ["marked"] : [])].join(" "),
    title,
    label,
    full,
    warning: warned ? warnings : undefined,
    shortcut: band === "sv" ? undefined : "+",
    station: drawing,
    name: step.n,
    kind: info.kind,
    detail: info.detail,
    status,
    delta,
    tone: mark?.tone,
    unfinished,
    changed,
    input: c.takesInput,
    output: band === "sv" ? null : c.hasOutput ? "" : "end",
    raw: step.raw,
    phase: runPhase,
  };
}
