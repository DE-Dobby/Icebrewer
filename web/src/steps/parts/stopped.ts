// A run which stopped on a chosen part: which file, which part, choose again.
import { editorRead } from "../../core/server";
import { redraw, selectStep, use, state } from "../../core/store";
import type { Stopped } from "./Section";

export const run: { stopped: Stopped | null } = { stopped: null };

let asked = 0;
function stop(found: Stopped | null, show = true) {
  run.stopped = found;
  const key = found && Object.keys(state.N).find((k) => state.N[k].parts?.[found.file]);
  // Its error may name another step than the one which reads the file.
  if (!key || !show) return redraw();
  state.es = null;
  selectStep(key);
  use();
  // Low windows show little of a panel: bring the box into sight.
  requestAnimationFrame(() => document.querySelector(".ptStop")?.scrollIntoView({ block: "center" }));
}

/** Call with a run's answer. A run tells a failed step inside its answer, without
    the parts it missed. The program is asked for them, so that no sentence has
    to be taken apart. */
export async function ptStoppedRun(answer: { missing_parts?: Stopped; failure?: { step?: string }; error?: string }) {
  stop(answer.missing_parts || null);
  const mine = ++asked, at = state.sel;
  const step = answer.failure?.step;
  const chosen = !answer.missing_parts && answer.error && step !== undefined ? state.N[step]?.parts : undefined;
  if (!chosen) return;
  const files = Object.keys(chosen).sort((a, b) => Number(answer.error!.includes(b)) - Number(answer.error!.includes(a)));
  for (const file of files) {
    const read = await editorRead("read-parts", { job: state.job, path: file, choice: chosen[file] }).catch(() => null);
    // A later run has its own answer.
    if (mine !== asked) return;
    // The step chosen meanwhile stays chosen.
    if (read?.missing?.length) return stop({ file, parts: read.missing }, state.sel === at);
  }
}
