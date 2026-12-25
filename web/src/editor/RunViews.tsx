// What shows around a run: the plan line, the outcome box, the live panel and
// the question before rows are appended again.
import { flushSync } from "react-dom";
import { fill, t } from "../core/i18n";
import {
  canResume, inputsFor, phaseLabel, resumeReason, rowLabel, stepRows, tableSummary, uncertainTables,
} from "../core/outcome";
import { confirmation, resumeRun, startRun, unwiredQuestion } from "../core/run";
import { loadWords } from "../core/session";
import { add, redraw, selectStep, state, undoEdit } from "../core/store";
import { order } from "../core/model";
import { schema } from "../core/kinds";
import { num } from "../core/values";
import { RunDateChip } from "./RunDate";
import { page } from "../core/session";
import { DupAdd } from "./Result";
import { runParts } from "./registry";
import { logOpener } from "./Reports";
import { commands, guard } from "./menu";
import { closeNow, Modal } from "./Messages";
import { useEditor } from "./useEditor";

export const executing = () => !!state.liveRun || state.localRun;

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
      <RunDateChip />
      <span id="plans">{line}</span>
      <button className="bt" id="addLoad" hidden={!keys.length || !!tables.length || s.localRun || !!s.liveRun} onClick={(e) => guard.run(() => {
        flushSync(addLoad);
        document.querySelector<HTMLElement>('#ins [data-c="0"]')?.focus();
      }, e.currentTarget)}>{t("addTarget")}</button>
      <div id="unused">{unusedText}</div>
    </div>
  );
}
const reaches = (a: string, b: string): boolean => a === b || state.E.some((e) => e[0] === a && reaches(e[1], b));

/** Selects the failed step on its settings, at the setting which broke. */
export const repair = {
  step: (key: string) => {
    if (runParts.tableRepair?.(key)) return;
    const n = state.N[key], check = (n.record as any)?.checks?.find((c: any) => !c.ok) || (state.lastFailure?.key === key && state.lastFailure.check);
    flushSync(() => selectStep(key, true));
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
  const hidden = !!(s.liveRun || s.localRun || !outcome || (!offer && (s.previewGraph || !tableSummary(outcome))));
  const running = executing();
  const failed = Object.keys(s.N).find((k) => s.S[k] === "failed") || (s.lastFailure && s.N[s.lastFailure.key] ? s.lastFailure.key : undefined);
  const relevant = failed && failed === s.lastFailure?.key ? inputsFor(failed!) : null;
  const edited = relevant && relevant.signature !== s.lastFailure.signature;
  const resumeFirst = canResume() && (!relevant || (edited ? relevant.valid : s.lastFailure.code !== "fix_settings"));
  const blocked = !Object.keys(s.N).length || s.busy || s.checkingInsert || !!s.rawConflict || !!s.review;
  const retry = s.lastFailure && s.lastFailure.code !== "fix_settings" && s.N[s.lastFailure.key] && inputsFor(s.lastFailure.key).signature === s.lastFailure.signature;
  const reason = offer && canResume() && retry ? t("retryHint") : offer ? resumeReason(outcome.resume) || (!canResume() ? t("resumeEdited") : "") : "";
  const date = outcome?.run_date;
  const failedLine = failed && !running ? (
    <>
      {(s.previewGraph ? t("previewFailedStep") : edited ? t("attempt") : t("failed")) + " · " + s.N[failed].n}
      <button className={resumeFirst ? "bt" : "bt p"} id="repair" onClick={() => repair.step(failed)}>{t("fixStep")}</button>
    </>
  ) : null;
  return (
    <>
      <section id="outcome" hidden={hidden}>
        <span id="failedStep" role="alert">{!hidden ? failedLine : null}</span>
        <b id="loadSummary" role="status">{hidden ? "" : tableSummary(outcome)}</b>
        <button title={date ? fill(t("rdResume"), { date }) : t("resumeHelp")} id="resumeRun" className={resumeFirst ? "bt p" : "bt"} hidden={!offer} disabled={blocked || !canResume()} onClick={keepFocus(resumeRun)}>{t("resumeJob")}</button>
        <button id="restartRun" className="bt" hidden={!offer} disabled={blocked} onClick={keepFocus((button) => startRun(false, button))}>{t("startOver")}</button>
        <span id="resumeReason">{hidden ? "" : [uncertainTables(outcome), reason, date && offer && canResume() && !blocked ? fill(t("rdResume"), { date }) : ""].filter(Boolean).join(" ")}</span>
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
// The jobs list links to one run, shown over the workflow, or to the failed step.
function fromAddress() {
  const url = new URL(location.href), params = new URLSearchParams(url.search);
  if (params.has("run") || params.has("history")) {
    commands.logs?.();
    logOpener.open(state.runs.find((r: any) => r.run_id === params.get("run")));
    url.searchParams.delete("run");
    url.searchParams.delete("history");
    history.replaceState(null, "", url);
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
  if (r?.waiting) body = t("waitOperation");
  else if (r?.starting) body = <h3 id="liveHeading">{t("running")}</h3>;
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

