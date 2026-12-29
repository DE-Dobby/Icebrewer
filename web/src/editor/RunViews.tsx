// What shows around a run: the plan line, the outcome box, the live panel and
// the question before rows are appended again.
import { flushSync } from "react-dom";
import { fill, t } from "../core/i18n";
import {
  resumeOffered, inputsFor, phaseLabel, resumeReason, rowLabel, statusText, stepRows, stoppedSaid, tableSummary, uncertainTables,
} from "../core/outcome";
import { confirmation, resumeOverCode, startRun, unwiredQuestion } from "../core/run";
import { loadWords, taken } from "../core/session";
import { add, redraw, selectStep, use, state, undoEdit } from "../core/store";
import { order } from "../core/model";
import { schema } from "../core/kinds";
import { num } from "../core/values";
import { page } from "../core/session";
import { DupAdd } from "./Result";
import { runParts } from "./registry";
import { commands, guard } from "./menu";
import { closeNow, historyHref, Modal } from "./Messages";
import { open as openPreview } from "../flow/state";
import { useEditor } from "./useEditor";
import { waitText } from "../ui/range";
import { readData, request } from "../core/server";

export const executing = () => !!state.liveRun || state.localRun;

/** Give up the attempts which are left. */
async function stopRetry(run_id: string) {
  try {
    const data = await readData(await request("retry_stop", { job: state.job, run_id }));
    if (data.error) throw Error(data.error);
  } catch (error: any) {
    state.alert = error.message || t("actionError");
    redraw();
  }
}

/** The notice is of a Stop which left no run of its own: what is recorded is the run before. */
const stoppedSince = (s: { notice: string; runs: any[]; runBefore: string }) =>
  (s.notice === t("lineStoppedEarly") || s.notice === t("lineCancelled"))
  && String(s.runs[0]?.run_id) + " " + s.runs[0]?.started === s.runBefore;

/** How the latest run ended, when, and over how many steps. */
function LastRun({ run, steps, before }: { run: any; steps: number; before: boolean }) {
  const lang = document.documentElement.lang || "en", at = new Date(run.started);
  const day = at.toDateString() === new Date().toDateString()
    ? new Intl.RelativeTimeFormat(lang, { numeric: "auto" }).format(0, "day")
    : at.toLocaleDateString(lang, { month: "short", day: "numeric" });
  return (
    <span id="lastRun" className={before ? "mu" : run.status === "success" ? "good" : run.status === "failed" || run.status === "partial" ? "bad" : "mu"}>
      <b>{t(before ? "runBefore" : "lastRun") + " " + statusText(run.status).toLocaleLowerCase(lang)}</b>
      {" · " + day + " " + at.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}
      {steps ? " · " + fill(t("histSteps"), { count: num(steps) }) : null}
    </span>
  );
}

/** "Planned · …" under the graph, and after a run what was written. */
export function Receipt() {
  const s = useEditor();
  const keys = Object.keys(s.N);
  const tables = keys.filter((k) => s.N[k].t === "load"), raw = keys.filter((k) => s.N[k].raw);
  const append = t("append"), overwrite = t("overwrite");
  const target = (k: string) => s.N[k].t === "load"
    ? (s.N[k].c[0][1] || t("chooseTable")) + " (" + loadWords(s.N[k]) + ")"
    : s.N[k].raw + " (" + (s.N[k].c[1][1] === "true" ? append : overwrite) + ")";
  const plans = [...tables, ...raw].map(target);
  const ends = keys.filter((k) => !s.E.some(([a]) => a === k));
  const unused = tables.length ? ends.filter((k) => !["load", "chk"].includes(s.N[k].t) && !s.N[k].raw) : [];
  const newFiles = keys.some((k) => s.N[k].t === "file" && s.N[k].c[1][1] === "true" && keys.some((j) => s.N[j].t === "agg" && reaches(k, j)));
  const unusedText = [...unused.map((k) => t("unusedResult").replace("{name}", () => (keys.some((j) => k !== j && s.N[j].n === s.N[k].n) ? s.N[k].n + " (" + k + ")" : s.N[k].n))),
    ...(tables.length && newFiles ? [t("tbNewAggregate")] : [])].join(" · ");
  let line = !s.baseline ? "" : !keys.length ? t("startWithSource") : plans.length ? t("planned") + " · " + plans.join(", ") : t("addDestination");
  if (s.receipt && !s.localRun && !s.liveRun) {
    const written = keys.filter((k) => {
      const r = s.receipt![k];
      return r && (r.raw_status === "rawSaved" || (r.committed != null && !["unchanged", "already_loaded"].includes(r.outcome)));
    });
    if (written.length) line = t("writes") + " · " + written.map(target).join(", ");
    else if (!tables.length) {
      const counts = ends.map((k) => stepRows(s.receipt![k])).filter((v) => v != null);
      if (counts.length) line = t("noneLoaded").replace("{rows}", num(counts.reduce((a, b) => a + b, 0)));
    }
  }
  const addLoad = () => {
    const last = order(state).at(-1);
    if (last && !state.busy) add("load", state.N[last].x, state.B2 + 16, last);
  };
  return (
    <div id="receipt">
      <span id="plans">{line}</span>
      <button className="bt" id="addLoad" hidden={!keys.length || !!tables.length || s.localRun || !!s.liveRun} onClick={(e) => guard.run(() => {
        flushSync(addLoad);
        document.querySelector<HTMLElement>('#ins [data-c="0"]')?.focus();
      }, e.currentTarget)}>{t("addTarget")}</button>
      {s.baseline && s.runs[0] && s.runs[0].status !== "running" && !s.localRun && !s.liveRun ? <LastRun run={s.runs[0]} before={stoppedSince(s)} steps={s.counted?.run === s.runs[0].run_id ? s.counted!.steps : 0} /> : null}
      <div id="unused">{unusedText}</div>
    </div>
  );
}
const reaches = (a: string, b: string): boolean => a === b || state.E.some((e) => e[0] === a && reaches(e[1], b));

/** Selects the failed step on its settings, at the setting which broke. */
export const repair = {
  step: (key: string, failed?: any) => {
    if (runParts.tableRepair?.(key)) return;
    const n = state.N[key], check = failed || (n.record as any)?.checks?.find((c: any) => !c.ok) || (state.lastFailure?.key === key && state.lastFailure.check);
    flushSync(() => { selectStep(key); use(); });
    let field: string | null = null;
    if (n.t === "chk" && check) {
      flushSync(() => runParts.checkReveal?.(key, check));
      const i = schema.chk.indexOf(check.rule) - 1;
      const j = n.rules.findIndex((r: any) => r.kind === check.rule &&
        (r.kind === "not_null" || !check.columns?.length || check.columns.includes(r.col)));
      field = i >= 0 ? `[data-c="${i}"]` : j >= 0 ? `[data-rule="${j}"][data-field="col"]` : null;
    }
    const panel = document.getElementById("ins")!;
    ((field && panel.querySelector<HTMLElement>(field)) || panel.querySelector<HTMLElement>("[data-c], [data-rule], #parentStep"))?.focus();
  },
};

export function Outcome() {
  const s = useEditor();
  const outcome = s.outcome;
  const offer = outcome && ["failed", "partial", "interrupted"].includes(outcome.status) && outcome.resume;
  const hidden = !!(s.liveRun || s.localRun || !outcome || (!offer && !tableSummary(outcome)));
  const running = executing();
  const failed = Object.keys(s.N).find((k) => s.S[k] === "failed") || (s.lastFailure && s.N[s.lastFailure.key] ? s.lastFailure.key : undefined);
  const relevant = failed && failed === s.lastFailure?.key ? inputsFor(failed!) : null;
  const edited = relevant && relevant.signature !== s.lastFailure.signature;
  const resumeFirst = resumeOffered() && (!relevant || (edited ? relevant.valid : s.lastFailure.code !== "fix_settings"));
  const blocked = !Object.keys(s.N).length || s.busy || taken() || s.checkingInsert || !!s.rawConflict || !!s.review;
  // After a stop there is nothing to restore.
  const retry = s.lastFailure && !["fix_settings", "interrupted"].includes(s.lastFailure.code) && s.N[s.lastFailure.key] && inputsFor(s.lastFailure.key).signature === s.lastFailure.signature;
  // A stop is nothing to repair.
  const stopped = !!outcome?.stopped;
  const offered_ = offer ? resumeReason(outcome.resume) || (!resumeOffered() ? t("resumeEdited") : "") : "";
  const reason = stopped ? [stoppedSaid(outcome), offered_].filter(Boolean).join(" ") : offer && resumeOffered() && retry ? t("retryHint") : offered_;
  const date = outcome?.run_date;
  const failedLine = failed && !running ? (
    <>
      {(stopped ? t("runStopped") : edited ? t("attempt") : t("failed")) + " · " + s.N[failed].n}
      {stopped ? null : <button className={resumeFirst ? "bt" : "bt p"} id="repair" onClick={() => repair.step(failed)}>{t("fixStep")}</button>}
    </>
  ) : null;
  return (
    <>
      <section id="outcome" hidden={hidden}>
        <span id="failedStep" role="alert">{!hidden ? failedLine : null}</span>
        <b id="loadSummary" role="status">{hidden ? "" : [stoppedSince(s) ? t("runBefore") : "", tableSummary(outcome)].filter(Boolean).join(" · ")}</b>
        <button title={date ? fill(t("rdResume"), { date }) : t("resumeHelp")} id="resumeRun" className={resumeFirst ? "bt p" : "bt"} hidden={!offer} disabled={blocked || !resumeOffered()} onClick={keepFocus(resumeOverCode)}>{t("resumeJob")}</button>
        <button id="restartRun" className="bt" hidden={!offer} disabled={blocked} onClick={keepFocus((button) => startRun(false, button))}>{t("startOver")}</button>
        <span id="resumeReason">{hidden ? "" : [uncertainTables(outcome), reason, date && offer && resumeOffered() && !blocked ? fill(t("rdResume"), { date }) : ""].filter(Boolean).join(" ")}</span>
      </section>
      <div role="status" id="removedEdit" hidden={!s.removed}>{s.removed} <button className="bt" id="undoEdit" onClick={() => undoEdit()}>{t("undoEdit")}</button></div>
      <div role="alert" id="alert" className="error" title={s.alertTitle || undefined}>{s.alert || (hidden ? failedLine : null)}{offered?.columns && offered.alert === s.alert && state.N[offered.key] ? <DupAdd step={offered.key} columns={offered.columns} /> : null}</div>
    </>
  );
}

/** The repeated key which the last request reported, offered beside its message. */
let offered: { key: string; columns?: string[]; alert: string } | null = null;
page.shown = (d, op) => {
  if (op === "dedupe") offered = { ...d, alert: state.alert };
  else if (op === "stopped") requestAnimationFrame(() => runParts.stopped?.(d));
  else if (op === "opened") fromAddress();
  else return;
  redraw();
};
// The jobs list and the history link to the failed step, to a preview, or (older) to a run.
function fromAddress() {
  const url = new URL(location.href), params = new URLSearchParams(url.search);
  // Older links to a run of this job lead to its page in the history.
  if (params.has("run") || params.has("history")) {
    return location.replace(historyHref(params.get("run")));
  }
  // A run of the history asks for the preview of its run date.
  if (params.has("preview")) {
    const day = params.get("preview");
    url.searchParams.delete("preview");
    history.replaceState(null, "", url);
    void openPreview(undefined, (state.runDate && day) || null);
  }
  // Edits which were brought back are not moved away from.
  if (!state.draft.discard && params.has("fix")) {
    const failed = Object.keys(state.N).find((k) => state.S[k] === "failed");
    if (failed) repair.step(failed);
  }
}

/** A button which was off while it worked takes the focus back. */
const keepFocus = (start: (button: HTMLButtonElement) => unknown) => async (e: React.MouseEvent<HTMLButtonElement>) => {
  const button = e.currentTarget;
  await start(button);
  requestAnimationFrame(() => {
    if (document.activeElement === document.body && !button.disabled && button.getClientRects().length) button.focus();
  });
};

const seconds = (value: number) => num(Math.floor(value || 0)) + t("sec");
const liveTitle = (x: any) => (x.title || x.name || "") + (x.raw ? " · " + (x.raw_status === "rawUsed" ? t("rawUsed") + " " : "↓ ") + x.raw : "");
export const stepReady = (step: any) => !!step && ["ok", "already"].includes(phase(step));
export const phase = (x: any) =>
  x.status === "blocked" ? "blocked" : x.status === "failed" ? "failed" : x.outcome === "no_new_files" ? "no_new_files"
    : x.status === "skipped" ? (x.outcome === "already_loaded" ? "already" : "skipped")
    : ["done", "success"].includes(x.status) ? "ok" : x.status;

export function LivePanel() {
  const s = useEditor();
  const r = s.liveRun;
  let body = null;
  if (r?.starting) body = <h3 id="liveHeading">{t("running")}</h3>;
  else if (r) {
    const matched = s.liveMatched;
    const active = Object.keys(r.steps).filter((k) => r.steps[k].status === "running");
    const selected = matched && s.inspectLive && r.steps[s.inspectLive] ? s.inspectLive : active[0];
    const current = r.steps[selected!];
    const needs = matched && ["join", "union"].includes(s.N[selected!]?.t) && current?.status === "waiting"
      ? s.E.filter(([a, b]) => b === selected && !stepReady(r.steps[a])).map(([a]) => s.N[a].n) : [];
    body = (
      <>
        <h3 id="liveHeading">{t("running")}</h3>
        {matched ? null : <p className="warn">{t("liveDifferent")}</p>}
        <div role="status">{active.length ? t("liveCurrent").replace("{step}", () => active.map((k) => liveTitle(r.steps[k])).join(", ")) : ""}</div>
        {tableSummary(r) ? <p>{tableSummary(r)}</p> : null}
        {current?.error ? <p className="error">{current.error}</p> : null}
        {needs.length ? <p>{t("needsSteps")} {needs.join(", ")}</p> : null}
        <progress aria-label={t("running")} value={Number(r.completed)} max={Number(r.total) || 1}></progress>
        {Object.entries<any>(r.steps).filter(([k, x]) => k === selected || x.status === "running").map(([k, x]) => {
          const done = ["done", "success"].includes(x.status), busy = x.status === "running";
          const time = num(x.duration ?? 0) + t("sec");
          const value = done && x.rows != null ? num(x.rows) + rowLabel(x.rows) + " · " + time : done ? time : busy ? seconds(x.duration) : phaseLabel(x);
          return <div key={k} className={"step " + x.status}><span>{done ? "✓ " : busy ? "● " : ""}{liveTitle(x)}</span><span>{value}</span></div>;
        })}
      </>
    );
  }
  if (r?.retry)
    body = (
      <>
        {body}
        <div className="rgWait" role="status">
          <p>{r.retry.said}</p>
          <p>{waitText(r.retry)}</p>
          <button type="button" className="bt" id="retryStop" onClick={() => stopRetry(r.run_id)}>{t("rgStop")}</button>
        </div>
      </>
    );
  return <aside className="ins" id="live" hidden={!r} aria-labelledby="liveHeading">{body}</aside>;
}

export function UnwiredConfirm() {
  useEditor();
  const c = unwiredQuestion.open;
  const answer = (then?: () => void) => () => {
    closeNow("unwiredConfirm");
    then?.();
  };
  return (
    <Modal id="unwiredConfirm" aria-labelledby="unwiredTitle" aria-describedby="unwiredText" open={!!c} onClose={() => unwiredQuestion.open?.cancel()}>
      <h3 id="unwiredTitle">{t("unwiredTitle")}</h3>
      <div id="unwiredText">{c?.lines.map((line) => <p key={line}>{line}</p>)}</div>
      <div className="answers">
        <button className="bt" id="cancelUnwired" autoFocus onClick={answer(c?.cancel)}>{t("connCancel")}</button>
        <button className="bt" id="runUnwired" onClick={answer(c?.run)}>{t("unwiredRun")}</button>
        {c?.places.map((p) => <button key={p.label} className="bt p" data-place="" onClick={answer(p.put)}>{p.label}</button>)}
      </div>
    </Modal>
  );
}

export function AppendConfirm() {
  useEditor();
  const c = confirmation.open;
  const answer = (then?: () => void) => () => {
    closeNow("appendConfirm");
    then?.();
  };
  return (
    <Modal id="appendConfirm" aria-labelledby="restartTitle" aria-describedby="appendRisk saferResume" open={!!c} onClose={() => confirmation.open?.cancel()}>
      <h3 id="restartTitle">{t("confirmRestart")}</h3>
      <p id="appendRisk">{c?.risk}</p>
      <p id="saferResume" hidden={!c?.resume}>{t("saferResume")}</p>
      <div>
        <button className="bt" id="cancelRestart" autoFocus onClick={answer(c?.cancel)}>{t("connCancel")}</button>
        <button className="bt" id="confirmRestart" onClick={answer(c?.start)}>{c?.button ?? t("startOver")}</button>
        <button className="bt p" id="preferResume" hidden={!c?.resume} onClick={answer(c?.resumeInstead)}>{t("resumeJob")}</button>
      </div>
    </Modal>
  );
}

