// The run date of the job: its chip under the graph, the panel of the rule and
// the question before a run. A port of run-date.html and run-date-dialog.html.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { fill, t } from "../core/i18n";
import { runDate as run, shifted } from "../core/run";
import * as rd from "../core/runDateRules";
import { canSave, jobPath, page, save, scheduleProgress } from "../core/session";
import { edit, redraw, state } from "../core/store";
import type { RunDate } from "../core/types";
import { restored, noteTurnedOn } from "./frame";
import { useEditor } from "./useEditor";
import { RangeAgain, RangeLast, RangeLink } from "../ui/RangeViews";
import * as range from "../ui/range";

/** A number of days which is out of range stays in the box and is not applied. */
const bad: { value: { text: string; rule: string } | null } = { value: null };
const agoValue = (text: string) => (/^\d+$/.test(text) && Number(text) <= 366 ? Number(text) : null);
// The red bar which refused it goes as soon as the number is right.
const settled = () => {
  if (state.alert === t("rdAgoRange")) state.alert = "";
};
const unfinished = () => !!bad.value && bad.value.rule === JSON.stringify(state.runDate);

/** One click from a step: the caller records the change with its own edit. */
export function ensureRunDate() {
  if (state.runDate) return false;
  state.runDate = rd.days();
  noteTurnedOn();
  return true;
}
/** A change of the rule is one edit of the job. */
export const setRule = (next: RunDate | null) => edit(() => void (state.runDate = next));
// Cancel and Undo of a step also take back the run date it turned on.
restored.after = (step) => {
  if (step.turnedOn && state.runDate && !state.savedRunDate && !rd.users().length) state.runDate = null;
};

// `show` is one request to open it: Chrome tells of a close a frame late, and a
// redraw before that must not open it again.
const panel = { open: false, show: false, kind: "", ago: false, off: null as string[] | null };
function openPanel() {
  if (state.busy || state.liveRun || !state.baseline) return;
  Object.assign(panel, { open: true, show: true, kind: "", ago: false, off: null });
  redraw();
}

export function RunDateChip() {
  const s = useEditor();
  const on = s.runDate;
  // While several days run, their ends stand here.
  const found = range.view.use().range;
  const days = found?.status === "running" ? range.dayText(found.first, found.last) + " ~ " + range.dayText(found.last, found.first) : "";
  return (
    <button type="button" id="rdChip" aria-haspopup="dialog" hidden={!s.baseline} className={on ? "on" : "off"}
      title={on ? on.timezone + " · " + t("rdNow") + " " + shifted(on) : ""} disabled={!!s.liveRun || s.localRun || s.busy} onClick={openPanel}>
      {!on ? t("rdUse") : days ? t("rdName") + ": " + days
        : `${t("rdName")} ${rd.short(shifted(on))} (${on.days_ago! > 1 ? "D-" + on.days_ago : t(on.days_ago ? "rdYesterday" : "rdToday")})`}
    </button>
  );
}

export function RunDatePanel() {
  const s = useEditor();
  const ref = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const on = !!s.runDate, rule = rd.rule(), broken = unfinished();
  useEffect(() => {
    const dialog = ref.current!;
    if (!panel.show || dialog.open) return;
    panel.show = false;
    setTyped(null);
    dialog.showModal();
    const box = document.getElementById("rdChip")!.getBoundingClientRect();
    dialog.style.left = Math.max(8, Math.min(box.left, innerWidth - dialog.offsetWidth - 8)) + "px";
    // The settings grow when the run date is switched on, so the side nearer the chip is the one held:
    // a chip low in the window keeps the bottom of the panel above it, and the panel grows upward.
    const above = box.top > innerHeight / 2;
    dialog.style.top = above ? "auto" : box.bottom + 6 + "px";
    dialog.style.bottom = above ? innerHeight - box.top + 6 + "px" : "auto";
    dialog.style.maxHeight = (above ? box.top : innerHeight - box.bottom) - 14 + "px";
    document.getElementById("rdOn")!.focus();
  });
  // A chosen "days ago" stays chosen while its number passes 0 or 1.
  if (broken) panel.kind = "n";
  if (panel.kind !== "n" || !panel.ago) panel.kind = rule.days_ago < 2 ? String(rule.days_ago) : "n";
  panel.ago = panel.kind === "n";
  const zones = panel.open ? [...new Set([rd.browserZone(), "UTC", ...((Intl as any).supportedValuesOf?.("timeZone") || []), rule.timezone])] : [];
  const text = typed ?? (broken ? bad.value!.text : String(rule.days_ago));
  const ago = agoValue(text);
  // The box's own change event: leaving it, Enter, and each step of its arrows.
  // React's onChange is every keystroke, and 400 passes through 40.
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const field = box.current!;
    const apply = () => {
      const next = agoValue(field.value);
      if (next !== null && state.runDate && next !== state.runDate.days_ago) setRule({ ...rd.rule(), days_ago: next });
      setTyped(null);
    };
    field.addEventListener("change", apply);
    return () => field.removeEventListener("change", apply);
  }, []);
  return (
    <dialog id="rdPanel" ref={ref} aria-labelledby="rdPanelTitle"
      onClose={() => { panel.open = false; const chip = document.getElementById("rdChip") as HTMLButtonElement; if (!chip.disabled) chip.focus(); }}
      onClick={(e) => {
        if (e.target !== e.currentTarget) return;
        const box = e.currentTarget.getBoundingClientRect();
        if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) e.currentTarget.close();
      }}>
      <div className="rdTop"><h3 id="rdPanelTitle">{t("rdName")}</h3><button type="button" className="bt" id="rdClose" onClick={() => ref.current!.close()}>{t("close")}</button></div>
      <label className="rdSwitch">{t("rdUse")}<input type="checkbox" role="switch" id="rdOn" autoFocus checked={on} onChange={(e) => {
        panel.off = null;
        if (e.currentTarget.checked) return setRule(state.savedRunDate ? { ...state.savedRunDate } : rd.days());
        const users = rd.users();
        if (!users.length) return setRule(null);
        panel.off = users;
        redraw();
        requestAnimationFrame(() => document.getElementById("rdKeep")!.focus());
      }} /></label>
      <div id="rdOff" role="alert" hidden={!panel.off}>
        <span>{panel.off ? t("rdOffAsk") : ""}</span>
        <ul>{panel.off?.map((name, i) => <li key={i}>{name}</li>)}</ul>
        <div>
          <button type="button" className="bt p" id="rdKeep" onClick={() => { panel.off = null; redraw(); document.getElementById("rdOn")!.focus(); }}>{t("rdKeep")}</button>
          <button type="button" className="bt" id="rdTurnOff" onClick={() => { panel.off = null; setRule(null); document.getElementById("rdOn")!.focus(); }}>{t("rdTurnOff")}</button>
        </div>
      </div>
      <div id="rdBody" hidden={!on}>
        <label htmlFor="rdKind">{t("rdDefaultLabel")}</label>
        <select id="rdKind" value={panel.kind} onChange={(e) => {
          const kind = e.currentTarget.value;
          bad.value = null;
          settled();
          setTyped(null);
          panel.kind = kind;
          panel.ago = kind === "n";
          if (kind !== "n") return setRule({ ...rd.rule(), days_ago: Number(kind) });
          if (rd.rule().days_ago < 2) setRule({ ...rd.rule(), days_ago: 2 });
          else redraw();
        }}>
          <option value="0">{t("rdToday")} (D-0)</option><option value="1">{t("rdYesterday")} (D-1)</option><option value="n">{t("rdEarlier")}</option>
        </select>
        <div id="rdAgoRow" hidden={panel.kind !== "n"}>
          {/* Nothing is applied while it is typed: 400 passes through 40, which is another day. */}
          <input type="number" id="rdAgo" ref={box} min="0" max="366" step="1" inputMode="numeric" aria-label={t("rdEarlier")} aria-invalid={broken} value={text}
            onInput={(e) => {
              const value = e.currentTarget.value;
              bad.value = agoValue(value) === null ? { text: value, rule: JSON.stringify(state.runDate) } : null;
              setTyped(value);
              if (!bad.value) settled();
              redraw();
            }} />
          {t("rdDaysBefore")}
        </div>
        <p className="rdHint" id="rdAgoLimit" role="alert" hidden={!broken}>{t("rdAgoRange")}</p>
        <label htmlFor="rdZone">{t("rdTimezone")}</label>
        <select id="rdZone" value={rule.timezone} onChange={(e) => setRule({ ...rd.rule(), timezone: e.currentTarget.value })}>
          {zones.map((zone) => <option key={zone} value={zone}>{zone}</option>)}
        </select>
        <p className="rdHint" id="rdNowLine" role="status" hidden={broken}>{t("rdNow")} <b id="rdNowDate">{on ? shifted({ ...rule, days_ago: ago ?? rule.days_ago }) : ""}</b></p>
      </div>
    </dialog>
  );
}

// ---- the question before a run ----
const question: { open: null | { date: string; opener: HTMLElement | null; done: (date: string | null) => void } } = { open: null };
run.ask = (opener) =>
  new Promise((done) => {
    if (question.open) return done(null);
    const date = opener?.id === "restartRun" ? state.outcome?.run_date : undefined;
    question.open = { date: date || shifted(state.runDate!), opener: document.activeElement as HTMLElement, done };
    redraw();
  });
/** A range runs from the saved file, so what is on the screen is saved first. */
async function runRange(chosen: range.Chosen) {
  const unsaved = () => canSave() || !!(state.job as any)?.fresh;
  if (unsaved()) {
    await save();
    // What was refused has been said, and nothing is run.
    if (unsaved()) return;
  }
  try {
    await range.start(state.job, state.title, chosen);
    scheduleProgress(0);
  } catch (error: any) {
    state.alert = error.message || t("actionError");
    redraw();
  }
}
const shellWord = (word: string) => (/^[\w./:-]+$/.test(word) ? word : "'" + word.replaceAll("'", "'\\''") + "'");

export function RunDateQuestion() {
  const s = useEditor();
  const ref = useRef<HTMLDialogElement>(null);
  const [date, setDate] = useState("");
  const [note, setNote] = useState("");
  const q = question.open;
  // The date of this question from its first draw, never the one asked before.
  const [asked, setAsked] = useState(q);
  if (q !== asked) {
    setAsked(q);
    if (q) setDate(q.date);
  }
  useEffect(() => {
    if (q && !ref.current!.open) {
      range.openForm(state.job);
      ref.current!.returnValue = "";
      ref.current!.showModal();
      document.getElementById("rdRunDate")!.focus();
    }
  }, [q]);
  useEffect(() => {
    setNote("");
    let current = true, again: ReturnType<typeof setTimeout>;
    const ask = () => rd.previous(date).then((previous) => {
      if (!current) return;
      if (previous === undefined) again = setTimeout(ask, 2000);
      else setNote(rd.loadedText(date, previous, rd.loadModes()));
    });
    if (q && date && date >= "0001-01-02") ask();
    return () => {
      current = false;
      clearTimeout(again);
    };
  }, [q, date]);
  useEffect(() => range.setFirst(date), [date]);
  const asks = range.form.use();
  // A file which was never saved has nothing to read, and a transform loads no days.
  const several = !(s.job as any)?.fresh && q?.opener?.id !== "transformOnly";
  const job = jobPath();
  // A file outside the project has no path this page could name.
  const file = job && !job.startsWith("external/") ? job : "";
  // Outside the frame, so that the frame's focus ring stays off the date.
  return createPortal(
    <dialog id="rdRun" ref={ref} aria-labelledby="rdRunTitle" onClose={() => {
      const open = question.open;
      if (!open) return;
      question.open = null;
      open.opener?.focus?.({ preventScroll: true });
      const confirmed = ref.current!.returnValue === "run" && !!date;
      const chosen = confirmed && asks.on ? range.chosen() : null;
      open.done(confirmed && !asks.on ? date : null);
      if (chosen) runRange(chosen);
    }}>
      <form method="dialog">
        <h3 id="rdRunTitle">{q ? fill(t("rdRunTitle"), { job: (s.job as any)?.filename || s.title }) : ""}</h3>
        <label htmlFor="rdRunDate">{asks.on ? t("rgFirst") : t("rdName")}</label>
        <div className="rdField"><input id="rdRunDate" type="date" min="0001-01-01" max="9999-12-31" required value={date} onChange={(e) => setDate(e.currentTarget.value)} /><span className="rdDay" id="rdRunDay">{rd.weekday(date)}</span></div>
        <RangeLast />
        <small className="rdSmall" id="rdRunDefault">{asks.on ? t("rgHint") : s.runDate ? t("rdDefault") + " " + rd.ruleWords(s.runDate) : ""}</small>
        {several && <RangeLink day={() => date} />}
        <p className="rdNote" id="rdRunNote" role="status">{asks.on ? range.formNote(asks) : note}</p>
        <RangeAgain />
        <details hidden={!file}><summary>{t("rdCommandLine")}</summary><code id="rdRunCommand">{"icebrewer run " + shellWord(file) + (asks.on ? " --from " + date + " --to " + asks.last + (asks.again ? " --again" : "") : " --date " + date)}</code></details>
        <div className="rdButtons"><button type="button" id="rdRunCancel" onClick={() => ref.current!.close()}>{t("connCancel")}</button><button className="rdGo" value="run" disabled={!range.goReady(asks)}>{asks.on ? range.goText(asks) : t("run")}</button></div>
      </form>
    </dialog>,
    document.body,
  );
}

// Save, Preview and Run go to an unfinished number of days as to any other field.
export function guardRunDate() {
  const missing = page.focusMissing;
  page.focusDate = () => {
    if (!unfinished()) return false;
    openPanel();
    state.alert = t("rdAgoRange");
    redraw();
    requestAnimationFrame(() => document.getElementById("rdAgo")?.focus());
    return true;
  };
  page.focusMissing = () => page.focusDate() || missing();
}
