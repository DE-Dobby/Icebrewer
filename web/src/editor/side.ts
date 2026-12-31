// What stands at the right side of the editor: the settings of the pressed step,
// the talk with the AI, or nothing. The step stays chosen while the AI is there,
// so that its rows stay below the canvas.
import { useSyncExternalStore } from "react";
import { jobAi } from "../core/can.ts";
import { redraw, state, subscribe } from "../core/store";
import { closeSchedule } from "./schedule";

export type Side = "ai" | "step" | null;
/** The column which the talk with the AI is drawn into (createPortal). */
export const AI_SIDE = "aiSide";

// Kept over a reload of the page. Nothing stored: the person has not chosen yet.
const room = "icebrewerAiSide:" + (typeof location === "undefined" ? "" : location.search);
const read = (): Side => {
  try {
    const kept = sessionStorage.getItem(room) as Side;
    return kept === "ai" && !jobAi() ? "step" : kept;
  } catch { return null; }
};
const stored = read();
let side: Side = stored ?? "step", touched = stored !== null, chosen: string | null = null;
const listeners = new Set<() => void>();
function turn(next: Side) {
  if (side === next) return;
  side = next;
  try { sessionStorage.setItem(room, next ?? "step"); } catch { /* closed after a reload then */ }
  listeners.forEach((listener) => listener());
}

export const sideNow = () => side;
/** Whether it has been opened or closed for this job. */
export const sideChosen = () => touched;
/** "step" shows the pressed step, "ai" the talk in its place, null neither. */
export function openSide(next: Side) {
  if (next === null && state.sel !== null) {
    state.sel = state.es = null;
    redraw();
  }
  if (next === "ai") closeSchedule();
  chosen = state.sel;
  touched = true;
  turn(next);
}
// Pressing another step brings its settings back. The step which a reload finds
// chosen again is not pressed: the talk stays.
let pressed = false;
if (typeof document !== "undefined")
  for (const kind of ["pointerdown", "keydown"]) document.addEventListener(kind, () => { pressed = true; }, { capture: true, once: true });
subscribe(() => {
  if (state.sel === chosen) return;
  chosen = state.sel;
  if (chosen !== null && pressed) turn("step");
});
export const useSide = () => useSyncExternalStore((hook) => (listeners.add(hook), () => void listeners.delete(hook)), sideNow);
