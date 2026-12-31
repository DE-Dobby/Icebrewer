// What the tab of the list of jobs has to change schedules: each control a piece
// of its own, and the panel on the right around the form which the editor has.
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { can } from "../core/can";
import { mayChange, type List } from "./api";
import { Box } from "./Dialogs";
import { onAirflow } from "./Place";
import { Panel } from "./Panel";
import { parts, timingWords } from "./timing";

/** The row whose form is open. ``key`` is the row's; ``job`` null where it was
 * never saved. */
export type Edited = { key: string; job: string | null; all?: boolean; title: string; tables: string[]; href: string | null };

/** The control of this name; where its row is gone, the first button of a row. */
export const focusOf = (name: string) =>
  (document.querySelector<HTMLElement>(`[data-f="${CSS.escape(name)}"]`) ?? document.querySelector<HTMLElement>(".scTable td.actions button"))?.focus();

export function JobName({ title, href }: { title: string; href: string | null }) {
  return href ? <a className="scName" href={href}>{title}</a> : <b>{title}</b>;
}

/** "수정", "예약 추가", or "보기" for who may run it and not change it. */
export function RowButton({ row, add, chosen, open }: { row: Edited; add: boolean; chosen: boolean; open: () => void }) {
  const edits = mayChange();
  if (!edits && (add || !can("start"))) return null;
  const word = t(!edits ? "schedView" : add ? "schedAdd" : "schedEdit");
  return <button type="button" className="bt" data-f={"sched:edit:" + row.key} aria-label={word + " · " + row.title} aria-expanded={chosen} onClick={open}>{word}</button>;
}

/** Today's pause and resume. Who may do neither reads which it is. */
export function Switch({ name, label, on, busy, flip }: { name: string; label: string; on: boolean; busy: boolean; flip: () => void }) {
  if (!can(on ? "schedule_pause" : "schedule_resume")) return <span className="mu">{t(on ? "schedOn" : "schedOff")}</span>;
  return <button type="button" className="scToggle" role="switch" aria-checked={on} aria-label={label} data-f={name} aria-disabled={busy} onClick={() => !busy && flip()}><i aria-hidden="true" /></button>;
}

/** Table care: its time in a small form, and the switch which turns it on. */
export function CareCard({ list, busy, why, save }: { list: List; busy: boolean; why: boolean; save: (maintain: object | null, zone?: string) => void }) {
  const { on, timing, keep_days } = list.care;
  const [open, setOpen] = useState(false);
  const [time, setTime] = useState("");
  const button = useRef<HTMLButtonElement>(null);
  const cares = can("schedule_save", { changes: { maintain: null } });
  const off = busy || list.file === "broken";
  const value = (at: string) => ({ daily: at, ...(keep_days ? { keep_days } : {}) });
  const zone = () => (list.timezone ? undefined : Intl.DateTimeFormat().resolvedOptions().timeZone);
  const shut = () => { setOpen(false); button.current?.focus(); };
  const change = () => {
    const [kind, held] = timing ? parts(timing) : ["daily", "04:00"];
    setTime(kind === "daily" ? held! : "04:00");
    setOpen(!open);
  };
  return (
    <div className="card scCare">
      <b>{t("schedCare")}</b>
      <span className="mu">{t(onAirflow(list) ? "placeCareIn" : "schedCareWhat")}</span>
      {cares && !on && why && <span className="mu">{t("schedCareWhy")}</span>}
      <span className="sp" />
      {!cares && <span>{on ? [t("schedCareOn"), timing && timingWords(timing)].filter(Boolean).join(" · ") : t("schedCareOff")}</span>}
      {cares && on && timing && (
        <span className="scMenuAt" onKeyDown={(e) => { if (e.key === "Escape" && open) { e.stopPropagation(); shut(); } }}>
          <button ref={button} type="button" className="bt" data-f="sched:careTime" aria-expanded={open} aria-disabled={off} onClick={() => !off && change()}>{timingWords(timing) + " ▾"}</button>
          {open && (
            <form className="scMenu scCareForm" onSubmit={(e) => { e.preventDefault(); save(value(time), zone()); shut(); }}>
              <label className="scField"><b>{t("schedCareTime")}</b><input type="time" required autoFocus value={time} onChange={(e) => setTime(e.target.value)} /></label>
              <div className="scActions end">
                <button type="button" className="bt" data-f="sched:careCancel" onClick={shut}>{t("connCancel")}</button>
                <button type="submit" className="bt p" data-f="sched:careSave" disabled={off}>{t("schedSaveShort")}</button>
              </div>
            </form>
          )}
        </span>
      )}
      {cares && <button type="button" className="scToggle" role="switch" aria-checked={on} aria-label={t("schedCare")} data-f="sched:careToggle" aria-disabled={off}
        onClick={() => !off && save(on ? null : value("04:00"), zone())}><i aria-hidden="true" /></button>}
    </div>
  );
}

/** Something was changed and not saved: asked before it is thrown away. */
export function Unsaved({ keep, drop }: { keep: () => void; drop: () => void }) {
  return (
    <Box title={t("schedUnsaved")} close={keep}>
      <p>{t("schedUnsavedMeans")}</p>
      <div className="scActions end">
        <button type="button" className="bt p" data-f="sched:keep" autoFocus onClick={keep}>{t("schedKeep")}</button>
        <button type="button" className="bt" data-f="sched:discard" onClick={drop}>{t("schedDiscard")}</button>
      </div>
    </Box>
  );
}

/** The panel on the right. */
export function Side({ edited, off, stamp, act, close, saved, done, unsaved, hrefOf, register }: {
  edited: Edited; off: boolean; stamp: string; act: React.ReactNode; close: () => void; saved: () => void; done: () => void;
  unsaved: (dirty: boolean) => void; hrefOf: (job: string) => string | null;
  register?: () => Promise<unknown>;
}) {
  const cure = (kind: string, table: string, job = edited.job!) => {
    const href = hrefOf(job);
    if (href) location.href = href + "&" + new URLSearchParams({ cure: kind, table });
  };
  // Escape closes it from the table too; a menu or a dialog has its own.
  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || document.querySelector("dialog[open], .scMenu")) return;
      // The same press would close the question which this one opens.
      e.preventDefault();
      close();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  });
  return (
    <aside className="scSide" aria-label={t("schedTitle") + " · " + edited.title}>
      <Panel key={edited.key} job={edited.job} all={edited.all} stamp={stamp} close={close} done={done} saved={saved} cure={cure} unsaved={unsaved} register={register}
        heading={{ off, title: edited.title, tables: edited.tables, href: edited.job && !edited.all ? edited.href : null, act }} />
    </aside>
  );
}
