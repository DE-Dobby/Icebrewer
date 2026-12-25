// The bars and dialogs of the job's file: draft, review, notice, conflict, leaving.
import { useEffect, useRef, type ReactNode } from "react";
import { frameCheck } from "../core/checks";
import { fill, t } from "../core/i18n";
import {
  discardEdits, discardRestored, flushDraft, keepEdits, loadFile, reviewed, save, unconfirmed,
} from "../core/session";
import { dirty, redraw, state } from "../core/store";
import { useEditor } from "./useEditor";

export function Bars() {
  const s = useEditor();
  return (
    <>
      <div id="draftNotice" hidden={!s.draft.message}>
        <span id="draftMessage" role="status" className={s.draft.error ? "error" : ""}>{s.draft.message}</span>
        {" "}<button id="discardDraft" hidden={!s.draft.discard} onClick={discardRestored}>{t("draftDiscard")}</button>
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

export function ConflictDialog() {
  const s = useEditor();
  return (
    <Modal id="conflict" aria-labelledby="changedTitle" open={!!s.conflict} onClose={() => { if (state.conflict) { state.conflict = null; redraw(); } }}>
      <h3 id="changedTitle">{t("fileChanged")}</h3>
      <p id="changedDetail">{s.conflict?.detail}</p>
      <p>{t("replaceFile")}</p>
      <button className="bt" id="loadFile" disabled={!!s.conflict?.loadDisabled} onClick={loadFile}>{t("loadFile")}</button>
      {" "}
      <button className="bt" id="keepEdits" onClick={keepEdits}>{t("keepEdits")}</button>
    </Modal>
  );
}

/** Asks about unconfirmed edits before the Jobs link or the logo leaves the page. */
export const leave = { open: false };
export async function goHome(e: React.MouseEvent<HTMLAnchorElement>) {
  if (e.metaKey || e.ctrlKey || e.shiftKey || (!dirty() && !unconfirmed())) return;
  e.preventDefault();
  await flushDraft();
  if (!dirty() && !unconfirmed()) return location.assign("/jobs");
  leave.open = true;
  redraw();
}

export function LeaveDialog() {
  useEditor();
  const close = () => {
    if (!leave.open) return;
    leave.open = false;
    redraw();
  };
  const steps = leave.open ? Object.keys(state.N) : [];
  const unfinished = steps.find((k) => state.N[k].insert || frameCheck(k).count);
  return (
    <Modal id="leave" aria-labelledby="leaveQuestion" open={leave.open} onClose={close}>
      <h3 id="leaveQuestion">{t("leaveQuestion")}</h3>
      <button className="bt" id="stay" autoFocus onClick={close}>{t("leaveStay")}</button>
      {" "}
      <button className="bt" id="discard" onClick={() => { close(); discardEdits("/jobs"); }}>
        {leave.open ? t(!unconfirmed() ? "leaveAsDraft" : state.draft.discard ? "leaveDraft" : "discardChanges") : t("discardChanges")}
      </button>
      {" "}
      <button
        className="bt p"
        id="saveLeave"
        hidden={leave.open && !steps.length}
        disabled={!!unfinished}
        aria-describedby="leaveWhy"
        onClick={async () => {
          closeNow("leave");
          close();
          await save();
          if (!dirty() && !document.querySelector("dialog[open]")) location.assign("/jobs");
        }}
      >
        {t("saveLeave")}
      </button>
      <p id="leaveWhy">{unfinished ? fill(t("saveLeaveBlocked"), { step: state.N[unfinished].n }) : ""}</p>
    </Modal>
  );
}

