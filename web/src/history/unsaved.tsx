// The editor holds changes which the job file does not have yet. Restoring or
// receiving would write that file under them, so it waits.
import { useState } from "react";
import { t } from "../core/i18n.ts";
import { discardEdits, save, unconfirmed } from "../core/session.ts";
import { dirty, state } from "../core/store.ts";

export const unsaved = () => !!dirty() || unconfirmed();

export function Unsaved({ busy, onSave }: { busy: boolean; onSave: (work: () => Promise<void>) => void }) {
  // Why a save from here did not go through: the editor's own message is behind a dialog.
  const [failed, setFailed] = useState("");
  const saveHere = () => onSave(async () => {
    await save();
    setFailed(unsaved() ? state.alert : "");
  });
  return (
    <div className="hsWarn" role="alert">
      <b>{t("histUnsaved")}</b>
      <p>{t("histUnsavedNext")}</p>
      {failed && <p className="hsError">{failed}</p>}
      <button type="button" className="bt" disabled={busy} onClick={saveHere}>{t("saveJob")}</button>{" "}
      <button type="button" className="bt" disabled={busy} onClick={() => discardEdits(location.href)}>{t("discardChanges")}</button>
    </div>
  );
}
