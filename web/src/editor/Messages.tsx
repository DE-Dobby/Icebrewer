// The bars and dialogs of the job's file: draft, review, notice, conflict, leaving.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { frameCheck } from "../core/checks";
import { fill, t } from "../core/i18n";
import {
  abandonDraft, copyName, discardEdits, discardRestored, flushDraft, keepEdits, loadFile, refresh, reviewed, save, saveAs, unconfirmed, takeOver,
} from "../core/session";
import { settingLabel, stepLabel, valueWords } from "../history/model";
import { dirty, redraw, state } from "../core/store";
import { has } from "../core/can";
import { codeFiles } from "../core/code-files";
import { stepName } from "../ui/stepName";
import { useEditor } from "./useEditor";

export function Bars() {
  const s = useEditor();
  return (
    <>
      <div id="draftNotice" hidden={!s.draft.message}>
        <span id="draftMessage" role="status" className={s.draft.error ? "error" : ""}>{s.draft.message}</span>
        {" "}<span id="draftWho">{s.draft.who}</span>
        {" "}<button className="bt" id="takeDraft" hidden={!s.draft.take} onClick={takeOver}>{t("draftContinue")}</button>
        {" "}<button id="discardDraft" hidden={!s.draft.discard} onClick={discardRestored}>{t("draftDiscard")}</button>
      </div>
      <div id="changedElsewhere" role="status" hidden={!s.changed}>
        {s.changed}{" "}<button className="bt" id="compareChanged" onClick={() => refresh()}>{t("compareChoose")}</button>
      </div>
      <div id="rawConflict" role="alert">{s.rawConflict}</div>
      <div id="review" role="status" hidden={!s.review}>
        <button className="bt" id="reviewed" onClick={reviewed}>{t("reviewed")}</button>
        {" "}{t("fileReloaded")} {t("reviewAgain")} <strong id="destinations">{s.review?.destinations}</strong>
      </div>
      <div id="notice" role="status" hidden={!s.notice}>{s.notice}</div>
    </>
  );
}

/** Where the job is long in coming. Loading the page anew drops the open which
 * is under way, so that its answer cannot replace a later one. */
export function OpenSlow() {
  const s = useEditor();
  if (!s.openSlow) return null;
  return (
    <div id="openSlow" role="status">
      <p>{t("filesSlow")}</p>
      <button type="button" className="bt" onClick={() => location.reload()}>{t("filesRetry")}</button>
      <a className="bt" href="/jobs">{t("jobs")}</a>
    </div>
  );
}

/** Closes a dialog before the handler goes on. The state closes it only with
 * the next drawing, and until then the file is not checked: Save, Run and
 * Resume would be refused. */
export const closeNow = (id: string) => (document.getElementById(id) as HTMLDialogElement).close();

/** A dialog which is open while `open`. Escape closes it and calls onClose. */
export function Modal({ id, open, onClose, children, ...rest }: { id: string; open: boolean; onClose: () => void; children: ReactNode; [more: string]: any }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);
  return <dialog id={id} ref={ref} onClose={onClose} {...rest}>{children}</dialog>;
}

/** Step by step what "mine" has which the other version does not. */
function Differs({ found, draft }: { found: any; draft: boolean }) {
  if (!found) return null;
  // Why it cannot be written is for Save to say, not for this question.
  if (found.error) return <p id="differs">{t("differsFailed")}</p>;
  const absent = draft ? t("onlyTheirs") : t("onlyFile");
  const pair = (type: string, x: any) => x.lines
    ? settingLabel(type, x.setting)
    : settingLabel(type, x.setting) + ": " + valueWords(type, x.setting, x.before) + " → " + valueWords(type, x.setting, x.after);
  const rows: string[] = [
    ...found.changed.map((step: any) => stepLabel(step) + " · " + (step.settings.map((x: any) => pair(step.type, x)).join(" · ") || t("histRenamed"))),
    ...found.added.map((step: any) => stepLabel(step) + " · " + t("onlyMine")),
    ...found.removed.map((step: any) => stepLabel(step) + " · " + absent),
    ...found.job.map((x: any) => pair("", x)),
  ];
  const what: Record<string, string> = {
    draft: t("onlyDraft"), comments: t("onlyComments"), layout: t("onlyLayout"),
    settings: t("onlySettings") + (found.hidden?.length ? " (" + found.hidden.map((x: string) => settingLabel("", x)).join(", ") + ")" : ""),
  };
  const only = (found.only ?? []).map((x: string) => what[x]).join(", ");
  return (
    <div id="differs">
      <p>{rows.length ? t(draft ? "differsTheirs" : "differsFile") : only ? fill(t("differsOnly"), { what: only }) : t("differsNone")}</p>
      <ul>{rows.map((row, i) => <li key={i}>{row}</li>)}</ul>
      {found.unfinished?.length ? <p id="differsLeft">{fill(t("differsLeft"), { names: found.unfinished.map((x: string) => state.N[x]?.defaultTitle ? stepName(x) : x).join(", ") })}</p> : null}
    </div>
  );
}

function SaveAs({ open }: { open: boolean }) {
  const [name, setName] = useState("");
  const [why, setWhy] = useState("");
  useEffect(() => {
    if (!open) return;
    setWhy("");
    let live = true;
    void copyName().then((offered) => live && setName(offered));
    return () => { live = false; };
  }, [open]);
  return (
    <form id="saveAsForm" onSubmit={async (e) => { e.preventDefault(); setWhy(await saveAs(name.trim())); }}>
      <p>{t("saveAsSame")}</p>
      <label>{t("saveAsName")} <input id="saveAsName" value={name} onChange={(e) => setName(e.target.value)} /></label>{" "}
      <button className="bt" id="saveAs" type="submit" disabled={!name.trim()}>{t("saveAs")}</button>
      <p id="saveAsWhy" role="alert">{why}</p>
    </form>
  );
}

export function ConflictDialog() {
  const s = useEditor();
  const draft = !!s.conflict?.draft;
  return (
    <Modal id="conflict" aria-labelledby="changedTitle" open={!!s.conflict} onClose={() => { if (state.conflict) { state.conflict = null; redraw(); } }}>
      <h3 id="changedTitle">{t(draft ? "draftOtherTitle" : "fileChanged")}</h3>
      <p id="changedBy">{s.conflict?.by}</p>
      <p id="changedDetail">{s.conflict?.detail}</p>
      <Differs found={s.conflict?.differs} draft={draft} />
      <p>{t(draft ? "draftOtherAsk" : "replaceFile")}</p>
      <p id="loadDrops" hidden={!!s.conflict?.loadDisabled}>{t("loadDrops")}</p>
      <button className="bt" id="loadFile" disabled={!!s.conflict?.loadDisabled} onClick={loadFile}>{t(draft ? "loadTheirs" : "loadFile")}</button>
      {" "}
      <button className="bt" id="keepEdits" onClick={keepEdits}>{t("keepEdits")}</button>
      <SaveAs open={!!s.conflict} />
    </Modal>
  );
}

/** Whether leaving would lose something: an edit of the job, or typed code. */
const unsaved = () => !!dirty() || unconfirmed() || codeFiles.dirty();

/** Asks about unconfirmed edits before the Jobs link or the logo leaves the page. */
export const leave = { open: false, to: "/jobs" };
export async function goHome(e: React.MouseEvent<HTMLAnchorElement> | MouseEvent, to = "/jobs") {
  if (e.metaKey || e.ctrlKey || e.shiftKey || !unsaved()) return;
  e.preventDefault();
  await flushDraft();
  if (!unsaved()) return location.assign(to);
  leave.to = to;
  leave.open = true;
  redraw();
}

/** The page of this job's runs, or of one of them. A job never saved has none of its own. */
export function historyHref(run?: string | null) {
  const job = state.historyJob || (typeof state.job === "string" ? state.job : "");
  const query = new URLSearchParams(job ? (run ? { job, run } : { job }) : {});
  return "/history" + (job ? "?" + query : "");
}

/** The run history of this job, asked about like any other way out. */
export function toHistory() {
  const to = historyHref();
  if (!unsaved()) location.assign(to);
  else void goHome(new MouseEvent("click"), to);
}

export function LeaveDialog() {
  useEditor();
  const close = () => {
    if (!leave.open) return;
    leave.open = false;
    redraw();
  };
  // Leaving for good waits for the draft to be removed.
  const [leaving, setLeaving] = useState<"" | "removing" | "failed">("");
  useEffect(() => void (leave.open || setLeaving("")), [leave.open]);
  const without = async () => {
    setLeaving("removing");
    if (!(await abandonDraft())) return setLeaving("failed");
    setLeaving("");
    // The question was closed meanwhile: the edits stay, and are kept anew.
    if (!leave.open) return void flushDraft();
    close();
    codeFiles.discard();
    discardEdits(leave.to);
  };
  // A draft which was written, or an earlier one of these edits, can stay behind.
  const kept = leave.open && (dirty() || unconfirmed()) && (!unconfirmed() || state.draft.discard);
  const steps = leave.open ? Object.keys(state.N) : [];
  const unfinished = steps.find((k) => state.N[k].insert || frameCheck(k).count);
  return (
    <Modal id="leave" aria-labelledby="leaveQuestion" open={leave.open} onClose={close}>
      <h3 id="leaveQuestion">{t("leaveQuestion")}</h3>
      <button className="bt" id="stay" autoFocus onClick={close}>{t("leaveStay")}</button>
      {" "}
      <button className="bt" id="leaveWithout" disabled={leaving === "removing"} onClick={without}>{t("leaveWithout")}</button>
      {" "}
      <button className="bt" id="keepLeave" hidden={!kept} disabled={leaving === "removing"} onClick={() => { close(); codeFiles.discard(); discardEdits(leave.to); }}>
        {t(!leave.open || !unconfirmed() ? "leaveAsDraft" : "leaveDraft")}
      </button>
      {" "}
      <button
        className="bt p"
        id="saveLeave"
        // While a run is being started or goes on apart, a Save would be refused.
        hidden={leave.open && (!has("jobs.edit") || !steps.length || state.localRun || state.apart || state.after)}
        disabled={!!unfinished || leaving === "removing"}
        aria-describedby="leaveWhy"
        onClick={async () => {
          closeNow("leave");
          close();
          await save();
          if (!dirty() && !codeFiles.dirty() && !document.querySelector("dialog[open]")) location.assign(leave.to);
        }}
      >
        {t("saveLeave")}
      </button>
      {leave.open && codeFiles.dirty() ? <p className="warn" id="leaveCode">{t("leaveCodeLost")}</p> : null}
      {leaving === "failed" ? <p className="error" id="leaveFailed" role="alert">{t("leaveFailed")}</p> : null}
      <p id="leaveWhy">{unfinished ? fill(t("saveLeaveBlocked"), { step: state.N[unfinished].n }) : ""}</p>
    </Modal>
  );
}

