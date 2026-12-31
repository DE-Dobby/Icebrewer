// The places of the AI screens in the editor and its button at the top. The screens are a part of their own (ai/), fetched once
// the job is read.
import { useEffect, useSyncExternalStore, type ComponentType } from "react";
import { has } from "../core/can.ts";
import { t } from "../core/i18n.ts";
import { state } from "../core/store.ts";
import { fetched } from "./fetched.tsx";
import { useScheduleOpen } from "./schedule.tsx";
import { openSide, sideNow, useSide } from "./side.ts";
import { useEditor } from "./useEditor";

interface AiPart { Over: ComponentType<{ hold: (on: boolean) => void }>; Below: ComponentType }
const useAiPart = fetched<AiPart>("editor-ai", "icebrewerAi");

// While a draft is shown, the job is not saved, previewed or run.
let held = false;
const hooks = new Set<() => void>();
const hold = (on: boolean) => {
  if (held === on) return;
  held = on;
  hooks.forEach((hook) => hook());
};
const watch = (hook: () => void) => (hooks.add(hook), () => void hooks.delete(hook));
export const useDraftShown = () => useSyncExternalStore(watch, () => held);

// What waits in the talk: a request which runs, or a draft which is not applied.
let waiting: "busy" | "draft" | null = null;
const marks = new Set<() => void>();
const watchMark = (hook: () => void) => (marks.add(hook), () => void marks.delete(hook));
export function setWaiting(next: typeof waiting) {
  if (waiting === next) return;
  waiting = next;
  marks.forEach((hook) => hook());
}

export function AiButton() {
  const open = useSide() === "ai", scheduling = useScheduleOpen();
  const marked = useSyncExternalStore(watchMark, () => waiting);
  useEffect(() => {
    if (scheduling && sideNow() === "ai") openSide("step");
  }, [scheduling]);
  useEffect(() => {
    // Pressed again, the chosen step still asks for its panel.
    const press = (e: MouseEvent) => {
      if (sideNow() === "ai" && (e.target as Element).closest("#cv .n")) openSide("step");
    };
    document.addEventListener("click", press);
    return () => document.removeEventListener("click", press);
  }, []);
  // Before the sentences of the talk, which a page without it is not given.
  if (!has("ai.use")) return null;
  const label = t("talkOpen") + (marked ? " · " + t(marked === "busy" ? "talkBusy" : "talkHasDraft") : "");
  return (
    <button type="button" className={"bt" + (open ? " aiOn" : "")} id="railAi" aria-pressed={open} aria-label={label} title={label} disabled={!!(state.liveRun || state.localRun)} onClick={() => openSide(open ? "step" : "ai")}>
      <svg className="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M10 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z M18 14l1 3 3 1-3 1-1 3-1-3-3-1 3-1z" /></svg>AI{marked && <i className={"aiMarkDot " + marked} aria-hidden="true" />}
    </button>
  );
}

function Fetched({ place }: { place: "Over" | "Below" }) {
  const { part, waiting } = useAiPart();
  if (!part) return place === "Over" ? <div className="aiLater">{waiting}</div> : null;
  return place === "Over" ? <part.Over hold={hold} /> : <part.Below />;
}

export function Ai({ place }: { place: "Over" | "Below" }) {
  return useEditor().revision ? <Fetched place={place} /> : null;
}
