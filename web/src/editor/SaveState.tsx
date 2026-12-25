// The one status of the top bar: saved to the file, or how much is not.
import { changedSteps } from "../core/changed";
import { fill, t } from "../core/i18n";
import { file } from "../core/session";
import { dirty } from "../core/store";
import { num } from "../core/values";
import { useEditor } from "./useEditor";

export function SaveState() {
  const s = useEditor();
  const changed = changedSteps();
  const clean = !!s.baseline && !dirty(), fresh = !!(s.job as any)?.fresh;
  const hidden = !s.baseline || ((fresh || file.unwritten) && clean && !Object.keys(s.N).length);
  let text = "";
  if (!hidden) {
    text = clean ? t("savedToFile") : changed?.size
      ? fill(changed.size === 1 ? t("stepChangedOne") : t("stepsChanged"), { n: num(changed.size) })
      : t("notSavedToFile");
    // With no file yet, the draft is the only copy.
    if (!clean && fresh && s.draft.stored) text += " · " + t("draftKept");
  }
  return <span id="saveState" role="status" hidden={hidden} title={t("draftTip")} className={!hidden && clean ? "clean" : undefined}>{text}</span>;
}
