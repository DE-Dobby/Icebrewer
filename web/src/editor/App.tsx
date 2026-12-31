// The page: the old page's elements, ids and classes in the same order.
import { type ReactNode, useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { codeFiles } from "../core/code-files";
import { t } from "../core/i18n";
import { can, has } from "../core/can";
import { RunOnly } from "./RunOnly";
import { busySave, canSave, ownEntry, save, scheduleProgress, taken } from "../core/session";
import { commands, gearMenu, moreMenu } from "./menu";
import { Bars, ConflictDialog, goHome, LeaveDialog, OpenSlow, toHistory } from "./Messages";
import { JobVersion, SaveState } from "./SaveState";
import { runChecking, startRun, stopChecking, resumeOverCode } from "../core/run";
import { returnFocus } from "../core/focus";
import { closeWide } from "../core/code-files";
import { LineBar } from "./LineBar";
import { AppendConfirm, LivePanel, Outcome, Receipt, TablesConfirm, UnwiredConfirm } from "./RunViews";
import { RunDateChip, RunDatePanel, RunDateQuestion } from "./RunDate";
import { Inspector } from "./Inspector";
import { places } from "./registry";
import { fetchPreview, Preview } from "./preview";
import { open as openPreview } from "../flow/state";
import { useEditor } from "./useEditor";
import { dirty, state } from "../core/store";
import { RangeDialog, RangeHeadStop, RangeReopen } from "../ui/RangeViews";
import { look, progress, stoppedText, view } from "../ui/range";
import { EditorPart } from "./EditorPart";
import { YamlColumn, YamlSwitch } from "./YamlView";
import { Ai, AiButton, useDraftShown } from "./ai";
import { BackHost } from "./GoBack";
import { SaveRunConfirm } from "./SaveRun";
import { ScheduleButton, SchedulePanel, useScheduleOpen } from "./schedule";
import { AI_SIDE, useSide } from "./side";

// One run history: the rail and the menu lead to its page, for this job.
commands.logs = toHistory;

// The colours of the job list. Only a success is green; a word which is not about one stays neutral.
function tone(msg: string) {
  if ([t("failed"), t("partialRun"), t("interrupted")].includes(msg)) return "problem";
  if (msg === t("waiting") || msg === t("rtState") || msg.startsWith(t("running"))) return "busy";
  return [t("success"), t("restored"), t("preview")].includes(msg) ? "" : "quiet";
}

/* The window where the rail stands at the left side (ui/base.css). */
const sideRail = () => matchMedia("(min-width: 901px)");
function watchRail(changed: () => void) {
  const side = sideRail();
  side.addEventListener("change", changed);
  return () => side.removeEventListener("change", changed);
}

/** The editor's buttons of the rail. Where the rail is at the side they stand in
    it, so that Tab goes through it from top to bottom. Else they are of the bar. */
function OnRail({ before, children }: { before?: string; children: ReactNode }) {
  const side = useSyncExternalStore(watchRail, () => sideRail().matches);
  const rail = document.getElementById("rail");
  const spot = useRef<HTMLSpanElement | null>(null);
  if (!side || !rail) return children;
  if (!spot.current) {
    spot.current = document.createElement("span");
    spot.current.style.display = "contents";
    rail.insertBefore(spot.current, before ? rail.querySelector(before) : null);
  }
  return createPortal(children, spot.current);
}
const Icon = ({ path }: { path: string }) => <svg className="ic" viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>;

function TopBar() {
  const s = useEditor();
  const SwitchView = places.switchView;
  // Between two days of a range no run is seen, and the job is still taken.
  const found = view.use().range;
  const ranging = found?.status === "running";
  const days = ranging ? found.days.map((day) => day.status).join() : "";
  // Each day of it is read at once.
  useEffect(() => scheduleProgress(0), [days]);
  // The last day of a stopped range succeeded, which is not to say the range was completed.
  const stopped = found && (!s.msg || s.msg === t("success")) ? stoppedText(found) : "";
  // A run of the job which started elsewhere is in the line before it is in the history.
  const entry = ownEntry(), starting = !!entry && !entry.where && !s.liveRun && !s.localRun && !s.apart && !s.after;
  const drafted = useDraftShown();
  const msg = ranging ? t("rgNth", progress(found)) : starting ? t("running") : stopped || s.msg;
  const resumable = !ranging && ["failed", "partial", "interrupted"].includes(s.outcome?.status) && !!s.outcome.resume?.available && !!s.outcome.run_id && !s.liveRun && !s.localRun;
  const edits = has("jobs.edit"), runs = edits && has("jobs.run");
  const empty = !Object.keys(s.N).length, blocked = empty || s.busy || s.checkingInsert || !!s.liveRun || !!s.rawConflict || ranging || drafted, own = taken();
  return (
    <div className="top" data-bar="page">
      <a className="home" href="/jobs" onClick={goHome}>{t("railJobs")}<i aria-hidden="true">/</i></a>
      <span className="identity">
        <span className="wf" title={s.title || undefined}>{s.title}</span>
        <EditorPart><JobVersion /></EditorPart>
        {edits ? <EditorPart><SaveState /></EditorPart> : <span className="chip" id="viewOnly">{t("viewOnly")}</span>}
        <EditorPart><YamlSwitch /></EditorPart>
        <span id="st" title={msg || undefined} className={"mu " + (ranging ? "busy" : tone(msg))}>{msg}</span>
        <EditorPart><RangeReopen /></EditorPart>
      </span>
      <span className="sp mu" id="draftKept" role="status">{!edits ? null : s.draft.kept && codeFiles.dirty() ? t("draftKeptCodeTab") : s.draft.kept}</span>
      {SwitchView ? <EditorPart><SwitchView /></EditorPart> : <button id="switchView" className="bt" hidden></button>}
      <OnRail><button className="railButton" id="gear" title={t("jobSettings")} aria-label={t("jobSettings")} aria-haspopup="menu" disabled={!!(s.liveRun || s.localRun)} onClick={(e) => gearMenu(e.currentTarget)}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z M12 2v3 M12 19v3 M2 12h3 M19 12h3 M4.9 4.9 7 7 M17 17l2.1 2.1 M4.9 19.1 7 17 M17 7l2.1-2.1" /></svg>
      </button></OnRail>
      {edits ? <EditorPart><RunDateChip /></EditorPart> : null}
      <EditorPart><ScheduleButton /></EditorPart>
      <button className="bt" id="railChanges" aria-pressed="false" title={t("histTitle")} aria-label={t("histTitle")} disabled={!!(s.liveRun || s.localRun) || ranging} onClick={() => commands.changes?.()}>
        <Icon path="M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z M12 7v5l3 2" /><span className="word">{t("histTitle")}</span>
      </button>
      <OnRail before=".runs"><button className="railButton" id="railLogs" onClick={() => commands.logs?.()}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z M12 7v5l3 2" /></svg>
        <span>{t("railHistory")}</span>
      </button></OnRail>
      <EditorPart><AiButton /></EditorPart>
      {edits ? <button id="more" className="bt" title={t("stepMore")} aria-label={t("stepMore")} aria-haspopup="menu" aria-expanded="false" onClick={(e) => moreMenu(e.currentTarget)}>•••</button> : null}
      {edits ? <>
      <button className="bt" id="save" title={own ? busySave() : t("saveJobTip")} disabled={blocked || own || !canSave()} onClick={save}>{t("saveJob")}</button>
      <button className="bt" id="verify" disabled={blocked || runChecking()} onPointerEnter={fetchPreview} onFocus={fetchPreview} aria-label={t("preview")} title={t("preview")} onClick={() => openPreview()}>
        <Icon path="M2 12s3.5-7 10-7s10 7 10 7s-3.5 7-10 7S2 12 2 12z M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z" /><span className="word">{t("preview")}</span>
      </button>
      {runs ? <>
      <button className="bt" id="transformOnly" hidden={!Object.values(s.N).some((n) => n.raw != null)} disabled={blocked || own || !!s.review || runChecking()} onClick={(e) => { closeWide(); void startRun(true, e.currentTarget); }}>{t("transformOnly")}</button>
      <EditorPart><RangeHeadStop /></EditorPart>
      <button className="bt p" id="goResume" hidden={!resumable} disabled={blocked || own || !!s.review} onClick={() => void resumeOverCode()}>{t("resumeJob")}</button>
      <button className={resumable ? "bt" : "bt p"} id="go" hidden={ranging} disabled={blocked || own || !!s.review} onClick={(e) => { if (runChecking()) return stopChecking(); returnFocus(e.currentTarget, "#resumeRun, #restartRun"); closeWide(); void startRun(false, e.currentTarget); }} aria-busy={runChecking()}><Icon path="M7 5l12 7l-12 7z" />{t(runChecking() ? "saveRunStop" : dirty() ? "saveRun" : "run")}</button>
      </> : null}
      </> : null}
      {!edits && has("jobs.run") ? <EditorPart><RunOnly /></EditorPart> : null}
    </div>
  );
}

export function App() {
  const s = useEditor();
  const hint = useRef<HTMLDivElement>(null);
  // The server writes its notice about copies beside the page's root.
  useLayoutEffect(() => {
    const notice = document.getElementById("copyNotice");
    if (notice) hint.current!.after(notice);
  }, []);
  // A range which this job runs is shown again, as after a reload.
  const opened = s.revision ? JSON.stringify(s.job) : "";
  useEffect(() => {
    if (opened) look(state.job, state.title);
  }, [opened]);
  const scheduling = useScheduleOpen();
  const side = useSide();
  // The jobs list leads here where a run asks first: Run is pressed for it.
  useEffect(() => {
    if (!s.revision || s.busy || new URLSearchParams(location.search).get("ask") !== "run") return;
    const run = document.getElementById("go") as HTMLButtonElement | null;
    if (!run || run.disabled) return;
    const url = new URL(location.href);
    url.searchParams.delete("ask");
    history.replaceState(history.state, "", url);
    run.click();
  });
  const Canvas = places.canvas!, Studio = places.studio, Dialogs = places.dialogs;
  return (
    <>
      <div className={["app", s.gone && "gone", s.unopened && "unopened", s.runDate && "rdDated", (s.liveRun || s.localRun) && "executing"].filter(Boolean).join(" ")} inert={s.unopened}>
        <EditorPart><TopBar /></EditorPart>
        <EditorPart><LineBar /></EditorPart>
        {(has("jobs.edit") ? !has("python.write") && codeFiles.dirty() : dirty()) && <p id="roleUnsaved" role="alert">{t("roleUnsaved")}</p>}
        <div id="menuHint" hidden aria-hidden="true" ref={hint}><b></b><small></small></div>
        <EditorPart><Bars /></EditorPart>
        <EditorPart><ConflictDialog /></EditorPart>
        <EditorPart><LeaveDialog /></EditorPart>
        <EditorPart><BackHost /></EditorPart>
        {has("jobs.edit") ? <EditorPart><Preview /></EditorPart> : null}
        <EditorPart><AppendConfirm /></EditorPart>
        <EditorPart><UnwiredConfirm /></EditorPart>
        <EditorPart><TablesConfirm /></EditorPart>
        <EditorPart><SaveRunConfirm /></EditorPart>
        <EditorPart><RunDatePanel /></EditorPart>
        <EditorPart><RunDateQuestion /></EditorPart>
        <EditorPart><RangeDialog /></EditorPart>
        <div id="cardMessages">
          <EditorPart><Receipt /></EditorPart>
          <EditorPart><Outcome /></EditorPart>
        </div>
        <div className="mid">
          <div className="vb" inert={s.inert && !s.localRun}>
            <div id="goneNote" role="alert">{s.gone}</div>
            {Studio && <EditorPart><Studio /></EditorPart>}
            <EditorPart><Canvas /></EditorPart>
            {has("ai.use") ? <EditorPart><Ai place="Over" /></EditorPart> : null}
          </div>
          <div className={side === "step" ? "ins" : "ins aside"} id="ins" inert={s.inert} hidden={!!s.liveRun || scheduling}>
            <EditorPart><Inspector /></EditorPart>
          </div>
          {has("ai.use") ? <div id={AI_SIDE} hidden={side !== "ai" || !!s.liveRun || s.localRun || scheduling}></div> : null}
          <EditorPart><SchedulePanel /></EditorPart>
          <EditorPart><LivePanel /></EditorPart>
          <EditorPart><YamlColumn /></EditorPart>
          {has("ai.use") ? <EditorPart><Ai place="Below" /></EditorPart> : null}
        </div>
        {Dialogs && <EditorPart><Dialogs /></EditorPart>}
      </div>
      {/* Beside the page, which is inert while a first open has failed. */}
      <EditorPart><OpenSlow /></EditorPart>
    </>
  );
}
