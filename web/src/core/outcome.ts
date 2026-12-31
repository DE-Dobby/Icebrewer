// How a run ended: the words for it, whether it can be resumed, and what a
// reply of the server puts on the cards. A port of parts of studio.html and index.html.
import { foldSteps } from "./fold.ts";
import { cardOf, nodesOf } from "./model.ts";
import { codeFiles } from "./code-files.ts";
import { t } from "./i18n.ts";
import { incomplete } from "./checks.ts";
import { nameMap, num } from "./values.ts";
import { dirty, graphKey, serialize, state } from "./store.ts";
import { stepStale } from "./server.ts";

/** A row of a sample as the values of its cells. */
export const rowValues = (row: any) =>
  Object.entries(row).map(([key, v]) => (typeof v == "object" ? JSON.stringify(key == "vector" && Array.isArray(v) ? `[${v.length}]` : v) : v));

export function statusText(status: string): string {
  const text: Record<string, () => string> = {
    success: () => t("success"), done: () => t("success"), partial: () => t("partialRun"), blocked: () => t("blockedStep"),
    failed: () => t("failed"), running: () => t("running"), interrupted: () => t("interrupted"), skipped: () => t("skipped"),
    stopped: () => t("runStopped"), held: () => t("held"),
    waiting: () => t("waiting"), not_run: () => t("not_run"), no_new_files: () => t("noNewFiles"), unchanged: () => t("sameRows"), already_loaded: () => t("already_loaded"),
  };
  return text[status]?.() ?? "";
}
/** A run which somebody stopped did not fail, whatever it is kept as. */
export const runText = (run: any) => (run.stopped ? t("runStopped") : statusText(run.status));
/** What is said of it: the tables which it had loaded before, and of a catch-up
 * the rounds which stay and how far they read. */
export function stoppedSaid(run: any, records: any[] = Object.values(run.steps ?? {})): string {
  if (!run.stopped_loaded?.length) return t("runStoppedNone");
  const rounds: any[] = records.find((r) => r?.rounds?.length)?.rounds ?? [];
  const saved = rounds.filter((r) => r.state === "saved");
  const label = saved.at(-1)?.label;
  const said = !saved.length ? t("runStoppedAfter") : t(label ? "runStoppedKeptTo" : "runStoppedKept");
  return said.replace("{count}", num(saved.length)).replace("{label}", () => label)
    .replace("{tables}", () => run.stopped_loaded.join(", "));
}
export const rowLabel = (n: unknown) => (n === 1 ? t("row") : t("rows"));
export const numRows = (n: number) => num(n) + rowLabel(n);
// A final check also validates the whole staged table. Its graph output remains
// the incoming batch, including in previously saved runs.
export const stepRows = (r: any) => (r?.lineage?.length ? r.rows : r?.account?.output ?? r?.rows);
export function phaseLabel(step: any): string {
  if (step.stopped) return t("runStopped");
  if (step.outcome === "no_new_files") return statusText("no_new_files");
  if (step.outcome === "nothing_new") return t("colNothingNew");
  // Only a resumed run skips a step as done. A stopped one never reached it.
  if (step.status === "skipped") return step.outcome === "already_loaded" ? t("stepAlreadyDone") : t("notStarted");
  if (step.status === "blocked" && step.blocked_by) return t("blockedByStep").replace("{step}", () => state.N[step.blocked_by]?.n || step.blocked_by);
  return statusText(step.status) || "";
}
export function tableSummary(run: any) {
  if (!run?.tables_total || run.tables_loaded == null) return "";
  // A run which succeeded misses no table: one which was not written already
  // holds what there was.
  if (run.status === "success") return run.tables_loaded ? "" : t("nothingNewRead");
  const summary = t("loadedSummary").replace("{loaded}", num(run.tables_loaded)).replace("{total}", num(run.tables_total));
  return run.published_tables?.length && run.tables_loaded === run.tables_total ? summary + " · " + run.published_tables.join(", ") : summary;
}
export const uncertainTables = (run: any): string =>
  run?.needs_reconciliation?.length ? t("reconcileTables").replace("{tables}", () => run.needs_reconciliation.join(", ")) : "";
export function resumeReason(resume: any) {
  if (!resume || resume.available) return "";
  const reasons: Record<string, () => string> = {
    different_file: () => t("resumeDifferent"), newer_run: () => t("resumeNewer"), source_changed: () => t("resumeSource"),
    timezone_changed: () => t("resumeTimezone"), upstream_changed: () => t("resumeUpstream"), kept_data_missing: () => t("resumeMissing"),
    expired: () => t("resumeExpired"), not_kept: () => t("resumeSize"),
  };
  // The sentence about a changed source says itself that the run cannot be resumed.
  if (resume.reason === "source_changed") return t("resumeSource");
  return t("cannotResume") + " " + (reasons[resume.reason]?.() || "");
}
/** Whether Resume may be pressed. Code which is typed and not saved does not
 * stand in the way: a press writes it first. */
export const resumeOffered = () => state.outcome?.resume?.available === true && !!state.outcome.run_id && !state.review;
export const canResume = () => resumeOffered() && !codeFiles.dirty();

export function inputsFor(key: string) {
  const all = serialize(), seen = new Set<string>();
  function visit(k: string) {
    if (!all[k] || seen.has(k)) return;
    seen.add(k);
    all[k].inputs.forEach(visit);
  }
  nodesOf(key, state.N[key]).forEach(visit);
  const signature = JSON.stringify([state.runDate, ...[...seen].map((k) => {
    const { x, y, name, ...data } = all[k];
    return [k, data];
  })]);
  // The job file has a node for each table of a collect step: the card is what can be incomplete.
  return { signature, valid: [...seen].every((k) => !incomplete(cardOf(state.N, k))) };
}

export const rawNote = (r: any) => {
  if (!r?.raw_status) return "";
  const labels: Record<string, () => string> = { rawSaved: () => t("rawSaved"), rawUsed: () => t("rawUsed"), rawPreview: () => t("rawPreview") };
  return labels[r.raw_status]?.() + " · " + r.raw + (r.raw_status === "rawUsed" || r.raw_rows == null ? "" : " · " + num(r.raw_rows) + rowLabel(r.raw_rows));
};

export function wasWritten(r: any) {
  // Live progress only exposes change counts after publication.
  const published = r?.committed != null || r?.added > 0 || r?.updated > 0 || r?.deleted > 0;
  return published && r.status !== "skipped" && !["unchanged", "already_loaded", "no_new_files", "needs_reconciliation"].includes(r.outcome);
}
export function netRows(r: any, mode: string) {
  // Load account.delta compares the total with the batch, not the prior table.
  if (r.after != null && r.current != null) return r.after - r.current;
  if (r.committed == null) return;
  const a = r.account || {};
  if (a.inserted != null && a.deleted != null) return a.inserted - a.deleted;
  if (mode === "append") return Object.values(a.inputs || {})[0];
}
export function rememberOutcome(d: any) {
  const latest = d.runs?.[0];
  state.lastFailure = null;
  const key = Object.keys(state.N).find((k) => d.results?.[k]?.status === "failed" || d.results?.[k]?.error);
  if (key && !d.counts_version)
    state.lastFailure = { key, check: d.results[key].checks?.find((c: any) => !c.ok), code: d.results[key].failure_code, signature: inputsFor(key).signature };
  // Earlier counts are historical. The server checks resume separately against the current inputs.
  state.outcome = latest ? { ...latest } : null;
}

// What Undo back to the failed definition puts back.
export const recovery: { view: { graph: string; d: any } | null } = { view: null };

export const rowCount = (n: number) => num(n) + rowLabel(n);

export function applyResults(d: any, op: string, finished = op === "run") {
  const { N, S } = state;
  stepStale(finished);
  foldSteps(N, d.results);
  foldSteps(N, d.last_load?.steps);
  if (d.failure?.step) d.failure.step = cardOf(N, d.failure.step);
  state.pick = null;
  state.written = new Set();
  state.receipt = finished && !d.counts_version && d.status === "success" ? d.results : null;
  if (op === "open" || op === "run") {
    rememberOutcome(d);
    // Only the exact failed definition may restore its receipt on Undo.
    recovery.view = state.lastFailure && !dirty()
      ? { graph: graphKey(), d: { ...d, results: nameMap(Object.entries<any>(d.results).map(([k, { preview, ...rest }]) => [k, rest])) } }
      : null;
  }
  if (d.counts_version) state.notice = state.notice ? state.notice + " " + t("earlierCounts") : t("earlierCounts");
  for (const [k, n] of Object.entries(N)) {
    const prior = d.last_load?.steps[k] ?? d.results[k],
      result = d.counts_version ? undefined : prior,
      sn = d.history[k];
    if (n.t === "load" && result) (result as any).net = netRows(result, d.counts_version ? undefined : d.steps[k]?.mode);
    delete n.previousError;
    if (finished && !d.counts_version && wasWritten(d.results[k])) state.written.add(k);
    n.record = result;
    n.sn = sn;
    n.cur = sn?.findIndex((x: any) => x.current);
    n.v = result?.preview?.map(rowValues);
    n.h = Object.keys(result?.preview?.[0] || {});
    n.r = stepRows(result) == null ? "" : rowCount(stepRows(result));
    n.error = result?.error && result.error;
    S[k] = result?.status === "blocked" ? "blocked"
      : n.error || result?.status === "failed" ? "failed"
      : result?.outcome === "no_new_files" ? "no_new_files"
      : result?.status === "skipped" ? (result.outcome === "already_loaded" ? "already" : "skipped")
      : result?.rows != null || result?.status === "done" ? "ok"
      : op === "run" && d.error && !d.resume_refusal && !result ? "skipped" : "new";
    if (!d.counts_version && d.failure?.step === k && !result?.status) {
      S[k] = "failed";
      n.error = d.error;
    }
  }
}

