// The one status of the top bar: saved to the file, or how much is not.
import { useSyncExternalStore } from "react";
import { changedSteps } from "../core/changed";
import { codeFiles } from "../core/code-files";
import { fill, t } from "../core/i18n";
import { file } from "../core/session";
import { dirty } from "../core/store";
import { num } from "../core/values";
import { isHeld, onHeld, versionNow } from "../history/held";
import { useEditor } from "./useEditor";

/** The number of the newest record, beside the job's name. Edits which are not
 * saved do not change it. */
export function JobVersion() {
  useEditor();
  const version = useSyncExternalStore(onHeld, versionNow);
  return version ? <span id="jobVersion" className="chip ver">v{version}</span> : null;
}

export function SaveState() {
  const s = useEditor();
  const held = useSyncExternalStore(onHeld, isHeld);
  const changed = changedSteps();
  const clean = !!s.baseline && !dirty() && !codeFiles.dirty(), fresh = !!(s.job as any)?.fresh;
  const hidden = !s.baseline || ((fresh || file.unwritten) && clean && !Object.keys(s.N).length);
  let text = "";
  if (!hidden) {
    text = clean ? t("savedToFile") : changed?.size
      ? fill(changed.size === 1 ? t("stepChangedOne") : t("stepsChanged"), { n: num(changed.size) })
      : t("notSavedToFile");
    // The change history records this save later.
    if (clean && held) text += " · " + t("histHeldShort");
    // With no file yet, the draft is the only copy.
    if (!clean && fresh && s.draft.stored) text += " · " + t(codeFiles.dirty() ? "draftKeptCodeTab" : "draftKept");
  }
  return <span id="saveState" role="status" hidden={hidden} title={t("draftTip")} className={!hidden && clean ? "clean" : undefined}>{text}</span>;
}
