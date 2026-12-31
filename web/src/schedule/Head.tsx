// The bar at the head of the schedule tab, and the places which the tab leaves open around its table.
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { can } from "../core/can";
import type { List } from "./api";
import { moment } from "./timing";

/** What another part of the schedule puts into the tab. */
export type Frame = {
  /** Where the schedule runs, at the start of this computer's bar. */
  choice?: React.ReactNode;
  /** A bar instead of this computer's. */
  head?: React.ReactNode;
  /** One line above the table. */
  above?: React.ReactNode;
  /** A column instead of the on/off switch; `key` is "all" or "job.<name>". */
  column?: { title: string; cell: (key: string) => React.ReactNode };
};

export function Menu({ list, pauseAll, airflow, turnOff }: { list: List; pauseAll?: (resume: boolean) => void; airflow: () => void; turnOff?: () => void }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const all = list.entries.filter((e) => e.key !== "maintain");
  const resume = !!all.length && all.every((e) => list.paused[e.name]);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!button.current!.parentElement!.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("focusin", away); };
  }, [open]);
  const pick = (then: () => void) => () => {
    setOpen(false);
    button.current!.focus();
    then();
  };
  return (
    <span className="scMenuAt" onKeyDown={(e) => { if (e.key === "Escape" && open) { setOpen(false); button.current!.focus(); } }}>
      <button ref={button} type="button" className="bt" data-f="sched:menu" aria-label={t("stepMore")} aria-expanded={open} onClick={() => setOpen(!open)}>•••</button>
      {open && (
        <div className="scMenu">
          {pauseAll && <button type="button" data-f="sched:pauseAll" disabled={!all.length} onClick={pick(() => pauseAll(resume))}>{t(resume ? "schedResumeAll" : "schedPauseAll")}</button>}
          <button type="button" data-f="sched:airflow" onClick={pick(airflow)}>{t("schedAirflow")}</button>
          {turnOff && <button type="button" data-f="sched:turnOff" onClick={pick(turnOff)}>{t("schedTurnOff")}</button>}
        </div>
      )}
    </span>
  );
}

export function Head({ list, busy, turnOn, turnOff, menu, choice }: { list: List; busy: boolean; turnOn: () => void; turnOff: () => void; menu: React.ReactNode; choice?: React.ReactNode }) {
  const silent = list.warnings.find((w) => w.code === "scheduleNoTick");
  const broken = list.warnings.find((w) => w.code === "scheduleBroken");
  const tick = list.tick ? moment(list.tick, list.timezone).split(" ").at(-1) : null;
  // Not woken since the last tick, or since it was turned on, whichever is later.
  const quiet = silent?.time ? moment(silent.time, list.timezone).split(" ").at(-1) : null;
  const turnsOn = can("schedule_on");
  // Ticking with no switch of this computer: ``icebrewer schedule run`` does it.
  const byCommand = list.on && !list.switched;
  const stuck = list.warnings.find((w) => w.code === "scheduleNoWaker");
  return (
    silent ? (
      <>
        {choice && <div className="card scHead">{choice}</div>}
        <div className="card scHead bad" role="alert">
          <div>
            <b>{t("schedSilentTitle")}</b>
            {/* The server's sentence holds the instant and the whole path, as the command line needs them. */}
            {quiet ? <><p>{t("schedSilentSince", { time: quiet })}</p><p>{t("schedSilentNext")}</p></> : <p>{silent.text}</p>}
          </div>
          <span className="scDo">
            {turnsOn && <button type="button" className="bt p" data-f="sched:turnOn" onClick={() => turnOn()}>{t("schedTurnOnAgain")}</button>}
            {menu}
          </span>
        </div>
      </>
      ) : (
        <div className="card scHead">
          {choice}
          <span className="scSay">
            <i className="scDot" data-on={list.on && !broken} aria-hidden="true" />
            <span>
              <b>{t(broken ? "schedBroken" : list.manual ? (list.on ? "placeRunnerOn" : "placeRunnerOff") : list.on ? "schedHereOn" : "schedHereOff")}</b>{" "}
              <span className="mu">{[stuck?.text, byCommand ? t("schedByCommand") : "", list.timezone, list.on && tick ? t("schedWoken", { time: tick }) : ""].filter(Boolean).join(" · ")}</span>
            </span>
          </span>
          <span className="scDo">
            {list.switched
              ? can("schedule_off") && <button type="button" className="bt" data-f="sched:turnOff" disabled={busy} onClick={turnOff}>{t("schedTurnOff")}</button>
              : turnsOn && !list.manual && <button type="button" className={byCommand ? "bt" : "bt p"} data-f="sched:turnOn" onClick={() => turnOn()}>{t(byCommand ? "schedKeepOn" : "schedTurnOn")}</button>}
            {menu}
          </span>
        </div>
      )
  );
}
