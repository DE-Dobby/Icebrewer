// Asks which date to run.
import { createPortal } from "react-dom";
import type { PreviousRun } from "../api/types.ts";
import { t } from "../core/i18n.ts";
import { rdDefaultDate, rdLoadedText, rdRuleWords, rdShellWord, rdWeekday } from "../core/runDate.ts";
import type { Rule } from "../core/runDate.ts";
import { createStore } from "../core/pageStore.ts";
import "../styles/run-date-dialog.css";

const store = createStore({ title: "", default: "", day: "", note: "", command: "", file: "" });

// Counts the notes asked for, over every job: a late one is not for this dialog.
let asked = 0;

const element = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

/** Resolves with the date, or null when cancelled. modes are the load types of
 * the job's tables. lookup(date) answers its last run. */
export function rdAsk({
  title,
  job,
  rule,
  date,
  modes = [],
  lookup,
}: {
  title: string;
  job?: string;
  rule: Rule;
  date?: string | null;
  modes?: string[];
  lookup: (day: string) => Promise<PreviousRun | null | undefined>;
}): Promise<string | null> {
  const dialog = element<HTMLDialogElement>("rdRun"),
    input = element<HTMLInputElement>("rdRunDate");
  if (dialog.open) return Promise.resolve(null);
  const opener = document.activeElement as HTMLElement | null;
  // A file outside the project has no path this page could name.
  const file = job && !job.startsWith("external/") ? job : "";
  input.value = date || rdDefaultDate(rule);
  const paint = () => {
    const day = input.value, mine = ++asked;
    store.set({ day: rdWeekday(day), note: "", command: "icebrewer run " + rdShellWord(file) + " --date " + day });
    const ask = () => lookup(day).then(previous => {
      if (mine !== asked || input.value !== day) return;
      if (previous !== undefined) store.set({ note: rdLoadedText(day, previous, modes) });
      // A lost answer is asked again while the question is on screen.
      else setTimeout(() => dialog.open && mine === asked && ask(), 2000);
    });
    if (day && day >= "0001-01-02") ask();
  };
  store.set({ title, default: t("rdDefault") + " " + rdRuleWords(rule), file });
  input.oninput = e => {
    e.stopPropagation();
    paint();
  };
  paint();
  dialog.returnValue = "";
  return new Promise(resolve => {
    element("rdRunCancel").onclick = () => dialog.close();
    dialog.onclose = () => {
      opener?.focus?.({ preventScroll: true });
      resolve(dialog.returnValue === "run" && input.value ? input.value : null);
    };
    dialog.showModal();
    input.focus();
  });
}

export function RunDateDialog() {
  const state = store.use();
  return createPortal(
    <dialog id="rdRun" aria-labelledby="rdRunTitle">
      <form method="dialog">
        <h3 id="rdRunTitle">{state.title}</h3>
        <label htmlFor="rdRunDate">{t("rdName")}</label>
        <div className="rdField">
          <input id="rdRunDate" type="date" min="0001-01-01" max="9999-12-31" required />
          <span className="rdDay" id="rdRunDay">{state.day}</span>
        </div>
        <small className="rdSmall" id="rdRunDefault">{state.default}</small>
        <p className="rdNote" id="rdRunNote" role="status">{state.note}</p>
        <details hidden={!state.file}>
          <summary>{t("rdCommandLine")}</summary>
          <code id="rdRunCommand">{state.command}</code>
        </details>
        <div className="rdButtons">
          <button type="button" id="rdRunCancel">{t("connCancel")}</button>{" "}
          <button className="rdGo" value="run">{t("run")}</button>
        </div>
      </form>
    </dialog>,
    document.body,
  );
}
