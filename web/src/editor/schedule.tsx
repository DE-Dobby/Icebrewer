// The job's schedule: its button on the bar, and the panel of the part (schedule/) beside the graph.
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { readData, send } from "../api/client";
import { t } from "../core/i18n";
import { has } from "../core/can";
import { edit, redraw, state } from "../core/store";
import { askSchedule, schedulePart } from "../schedule/part";
import { haltWord, timingOf } from "../schedule/timing";
import type { Halt, Timing } from "../schedule/api";
import { useEditor } from "./useEditor";

let open = false, label = "";
let halted: Halt | null = null;
const hooks = new Set<() => void>();
const set = (next: boolean, words = label, halt = halted) => {
  open = next;
  label = words;
  halted = halt;
  hooks.forEach((hook) => hook());
};
const watch = (hook: () => void) => (hooks.add(hook), () => void hooks.delete(hook));
export const useScheduleOpen = () => useSyncExternalStore(watch, () => open);
/** What the next opening of the panel is filled with, as "every day 09:00". */
let filled: string | undefined;
export const openSchedule = (fill?: string) => {
  filled = fill;
  set(true);
};
export const closeSchedule = () => set(false);
const useLabel = () => useSyncExternalStore(watch, () => label);
const useHalt = () => useSyncExternalStore(watch, () => halted);

export function ScheduleButton() {
  const s = useEditor(), job = s.lineJob, on = useScheduleOpen(), words = useLabel(), halt = useHalt();
  const [busy, setBusy] = useState(false);
  const ran = s.outcome?.run_id, succeeded = s.outcome?.status === "success";
  const ask = () => {
    if (!job) return;
    send("schedule_job", { job }).then((r) => readData<{ entry?: Timing | null; halt?: Halt | null }>(r))
      .then((d) => set(open, d.entry ? timingOf(d.entry) : "", d.entry ? d.halt ?? null : null), () => {});
  };
  // A run, and another tab or the terminal meanwhile, can stop or wake it.
  useEffect(() => {
    ask();
    window.addEventListener("focus", ask);
    return () => window.removeEventListener("focus", ask);
  }, [job, ran, succeeded]);
  const resume = async () => {
    setBusy(true);
    await send("schedule_resume", { job: halt!.resume }).then(ask, () => {});
    setBusy(false);
  };
  return (
    <span className="scAt">
      {halt?.kind === "paused" && succeeded && has("jobs.run") && (
        <span className="scStill" role="status">
          {t("schedStillPaused")}
          <button type="button" className="tx" data-f="sched:resumeBar" disabled={busy} onClick={() => void resume()}>{t("schedResume")}</button>
        </span>
      )}
      <button className={"bt" + (on || words ? " scOn" : "")} id="railSchedule" title={words || t("schedTitle")} aria-label={words && halt ? t("schedTitle") + " · " + haltWord(halt) : words || t("schedTitle")} aria-pressed={on} disabled={!!(state.liveRun || state.localRun)} onClick={() => set(!open)}>
        <svg className="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14v15H5z M5 10h14 M9 3v4 M15 3v4 M9 14h6" /></svg>
        <span className="word">{words && halt ? t("schedTitle") + " · " + haltWord(halt) : words || t("schedTitle")}</span>
      </button>
    </span>
  );
}

/** A change which lets a schedule run the job: the person goes on in the step's panel. */
export function cure(kind: string, table: string) {
  const load = Object.keys(state.N).find((k) => state.N[k].t === "load" && state.N[k].c[0][1] === table);
  const sources = Object.keys(state.N).filter((k) => state.N[k].t === "file");
  if (kind === "only_new" && sources.length)
    edit(() => { for (const k of sources) state.N[k].c[1][1] = "true"; state.sel = sources[0]; });
  else if ((kind === "upsert" || kind === "replace_date") && load)
    edit(() => { state.N[load].c[1][1] = kind; state.sel = load; });
  else {
    state.sel = sources[0] ?? Object.keys(state.N).find((k) => state.N[k].t === "db") ?? load ?? null;
    redraw();
  }
  set(false);
}

/** Null while the panel is closed. */
export function SchedulePanel() {
  const s = useEditor(), on = useScheduleOpen();
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState("");
  const opened = useRef<string | null>(null);
  // Pressing a step closes it: the panel beside the graph is then the step's.
  useEffect(() => {
    if (on && s.sel !== opened.current && s.sel !== null) set(false);
    opened.current = s.sel;
  }, [on, s.sel]);
  useEffect(() => {
    if (!on) return;
    const node = host.current!;
    let gone = false;
    askSchedule().then((part) => {
      if (gone) return;
      part.panel(node, {
        job: s.lineJob,
        fill: filled,
        close: () => { set(false); document.getElementById("railSchedule")?.focus(); },
        saved: (words, halt) => set(open, words, halt ?? null),
        cure,
      });
      filled = undefined;
    }, (e) => setFailed(e.message));
    return () => { gone = true; queueMicrotask(() => { if (!open) schedulePart.here()?.drop(node); }); };
  }, [on, s.lineJob]);
  if (!on) return null;
  return <div className="ins scheduleIns"><div ref={host} />{failed && <p className="error">{failed}</p>}</div>;
}
