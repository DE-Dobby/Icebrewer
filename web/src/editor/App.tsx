// The page: the old page's elements, ids and classes in the same order.
import { useLayoutEffect, useRef } from "react";
import { t } from "../core/i18n";
import { canSave, save } from "../core/session";
import { gearMenu, moreMenu } from "./menu";
import { Bars, ConflictDialog, goHome, LeaveDialog } from "./Messages";
import { SaveState } from "./SaveState";
import { startRun } from "../core/run";
import { AppendConfirm, LivePanel, Outcome, Receipt, UnwiredConfirm } from "./RunViews";
import { LogDialog } from "./Reports";
import { RunDatePanel, RunDateQuestion } from "./RunDate";
import { Inspector } from "./Inspector";
import { places } from "./registry";
import { PreviewWindow } from "../flow/Preview";
import { open as openPreview } from "../flow/state";
import { useEditor } from "./useEditor";
import { EditorPart } from "./EditorPart";

function TopBar() {
  const s = useEditor();
  const SwitchView = places.switchView;
  const empty = !Object.keys(s.N).length, blocked = empty || s.busy || s.checkingInsert || !!s.liveRun || !!s.rawConflict;
  return (
    <div className="top" data-bar="page">
      <a href="/jobs" style={{ color: "var(--od)", whiteSpace: "nowrap" }} onClick={goHome}>‹ {t("jobs")}</a>
      <a className="home" href="/jobs" aria-label={t("homeLink")} onClick={goHome}>
        <img className="mk" src="/icebrewer.svg" alt="" />
        <b className="br">Icebrewer</b>
      </a>
      <span className="identity">
        <span className="wf" title={s.title || undefined}>{s.title}</span>
        <EditorPart><SaveState /></EditorPart>
        <span id="st" className={[t("failed"), t("partialRun")].includes(s.msg) ? "mu problem" : "mu"}>{s.msg}</span>
      </span>
      <span className="sp mu" id="draftKept" role="status">{s.draft.kept}</span>
      {SwitchView ? <EditorPart><SwitchView /></EditorPart> : <button id="switchView" className="bt" hidden></button>}
      <button className="bt" id="gear" aria-label={t("jobSettings")} aria-haspopup="menu" onClick={(e) => gearMenu(e.currentTarget)}>⚙</button>
      <button id="more" className="bt" aria-label={t("stepMore")} aria-haspopup="menu" aria-expanded="false" onClick={(e) => moreMenu(e.currentTarget)}>•••</button>
      <button className="bt" id="save" title={t("saveJobTip")} disabled={blocked || !canSave()} onClick={save}>{t("saveJob")}</button>
      <button className="bt" id="verify" disabled={blocked} onClick={() => openPreview()}>{t("preview")}</button>
      <button className="bt" id="transformOnly" hidden={!Object.values(s.N).some((n) => n.raw != null)} disabled={blocked || !!s.review} onClick={(e) => startRun(true, e.currentTarget)}>{t("transformOnly")}</button>
      <button className="bt p" id="go" disabled={blocked || !!s.review} onClick={(e) => startRun(false, e.currentTarget)}>{t("run")}</button>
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
  const Canvas = places.canvas!, Studio = places.studio, Dialogs = places.dialogs;
  return (
    <div className={["app", s.gone && "gone", s.unopened && "unopened", s.runDate && "rdDated", (s.liveRun || s.localRun) && "executing"].filter(Boolean).join(" ")} inert={s.unopened}>
      <EditorPart><TopBar /></EditorPart>
      <div id="menuHint" hidden aria-hidden="true" ref={hint}><b></b><small></small></div>
      <EditorPart><Bars /></EditorPart>
      <EditorPart><ConflictDialog /></EditorPart>
      <EditorPart><LeaveDialog /></EditorPart>
      <EditorPart><PreviewWindow /></EditorPart>
      <EditorPart><LogDialog /></EditorPart>
      <EditorPart><AppendConfirm /></EditorPart>
      <EditorPart><UnwiredConfirm /></EditorPart>
      <EditorPart><RunDatePanel /></EditorPart>
      <EditorPart><RunDateQuestion /></EditorPart>
      <div id="cardMessages">
        <EditorPart><Receipt /></EditorPart>
        <EditorPart><Outcome /></EditorPart>
      </div>
      <div className="mid">
        <div className="vb" inert={s.inert && !s.localRun}>
          <div id="goneNote" role="alert">{s.gone}</div>
          {Studio && <EditorPart><Studio /></EditorPart>}
          <EditorPart><Canvas /></EditorPart>
        </div>
        <div className="ins" id="ins" inert={s.inert} hidden={!!s.liveRun}>
          <EditorPart><Inspector /></EditorPart>
        </div>
        <EditorPart><LivePanel /></EditorPart>
      </div>
      {Dialogs && <EditorPart><Dialogs /></EditorPart>}
    </div>
  );
}
