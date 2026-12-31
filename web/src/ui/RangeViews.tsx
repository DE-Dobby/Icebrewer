// The second date of the run dialog, and the dialog which shows a range as it runs.
import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { lang, t } from "../core/i18n.ts";
import { can, useMe } from "../core/can.ts";
import { rdWeekday } from "../core/runDate.ts";
import { num } from "../core/values.ts";
import * as range from "./range.ts";
import type { Day } from "./range.ts";
import "../styles/range.css";

/** Back to the range after its dialog was closed. */
export function RangeReopen() {
  const { range: found, open } = range.view.use();
  if (!found || open) return null;
  return (
    <button type="button" className="rgLink" id="rgShow" onClick={range.reopen}>
      {t("rgShow", { first: range.dayText(found.first, found.last), last: range.dayText(found.last, found.first) })}
    </button>
  );
}

/** The last day, under the first. */
export function RangeLast() {
  const { on, last } = range.form.use();
  if (!on) return null;
  return (
    <>
      <label htmlFor="rgLast" className="rgLabel">{t("rgLast")}</label>
      <div className="rdField">
        <input id="rgLast" type="date" min="0001-01-01" max="9999-12-31" required value={last}
          onChange={e => range.setLast(e.currentTarget.value)} />
        <span className="rdDay">{rdWeekday(last)}</span>
      </div>
    </>
  );
}

/** Shown where some day of the range has run before. */
export function RangeAgain() {
  const { on, again, ran } = range.form.use();
  if (!on || !ran) return null;
  return (
    <label className="rgAgain">
      <input type="checkbox" id="rgAgain" checked={again} onChange={e => range.setAgain(e.currentTarget.checked)} />
      {t("rgAgain")}
    </label>
  );
}

/** Between one day and several. */
export function RangeLink({ day }: { day: () => string }) {
  const { on } = range.form.use();
  return (
    <button type="button" className="rgLink" id="rgToggle" onClick={() => range.toggle(day())}>
      {on ? t("rgOne") : t("rgMany")}
    </button>
  );
}

const words = (day: Day) =>
  ({
    success: t("rgLoadedDay"),
    skipped: t("rgSkipped"),
    running: t("running"),
    retrying: t("rtState"),
    waiting: t("rgWaiting"),
    failed: day.loaded ? t("partialRun") : t("failed"),
    notrun: t("rgNotRun"),
    partial: t("rgPartDay"),
  })[day.status];

function headline(found: range.Range) {
  const { status, first } = found;
  const { asked, now, total } = range.progress(found);
  const short = (date: string) => range.dayText(date, first);
  if (status === "failed")
    return found.failed_day
      ? [
          t("rgStoppedAt", { date: short(found.failed_day), reason: found.reason ?? "" }),
          ...found.days.filter(day => day.date === found.failed_day && day.loaded).map(day => range.partText(day, first)),
          range.loadedText(found),
        ].join(" ")
      : found.reason;
  if (status === "done") return t("rgDone", { total });
  if (status === "stopped") return range.stoppedText(found);
  if (found.stopping && now >= 0) return found.writing ? t("rgStopping", { date: short(asked[now].date) }) : t("lineStopping");
  // Days which had run before are passed over, so the count starts after them.
  return t("rgRunning", { first: short(asked[0]?.date ?? first), total });
}

const weekday = (date: string) =>
  new Intl.DateTimeFormat(lang() || "en", { weekday: "short", timeZone: "UTC" }).format(Date.parse(date + "T00:00:00Z"));

/** The drawings of the steps stand in the editor's page. The jobs list, which
 * has a size to keep, has plain marks instead. */
const drawn = () => !!document.getElementById("art-bear");

/** A day as the step it is at: a table once it is loaded. */
function DayIcon({ status }: { status: Day["status"] }) {
  const loaded = status === "success" || status === "skipped";
  const band = loaded ? "sv" : "tr", symbol = loaded ? "kind-load" : status === "failed" ? "kind-error" : "kind-filt";
  return (
    <span className={"rgIcon " + band + (status === "waiting" || status === "notrun" ? " off" : "")}>
      {drawn() ? (
        <svg className={"station " + band} viewBox="-7 -7 30 30" aria-hidden="true">
          <use className="shape" href={"#shape-" + band} x={-7} y={band === "tr" ? -5.3 : -7} />
          <use href={"#" + symbol} width={16} height={16} />
        </svg>
      ) : null}
    </span>
  );
}

function detail(day: Day, first: string) {
  if (day.loaded) return range.partText(day, first);
  if (day.retry) return [day.retry.said, range.waitText(day.retry)].filter(Boolean).join(" · ");
  if (day.seconds != null) return t("rgTook", { n: num(Math.round(day.seconds * 10) / 10) });
  return "";
}

/** In the place of Run while a range runs. */
export function RangeHeadStop() {
  const { range: found } = range.view.use();
  useMe();
  if (found?.status !== "running" || !can("range_stop")) return null;
  return (
    <button type="button" className="bt rgHeadStop" id="rgHeadStop" disabled={found.stopping} onClick={range.stop}>
      <i aria-hidden="true" />{t("rgStop")}
    </button>
  );
}

export function RangeDialog() {
  const { open, range: found, job, title, busy, error, hurried } = range.view.use();
  useMe();
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    if (open && found && !dialog.open) {
      dialog.showModal();
      // Not the first button, which stops the run: Enter would press it.
      dialog.querySelector<HTMLElement>("#rgClose")?.focus({ preventScroll: true });
    } else if (!open && dialog.open) dialog.close();
  }, [open, found]);
  const running = found?.status === "running";
  const resume = found && !running && found.days.find(day => ["failed", "notrun", "partial"].includes(day.status));
  const waiting = running && !found.stopping ? found.days.find(day => day.retry) : undefined;
  return createPortal(
    <dialog id="range" ref={ref} aria-labelledby="rgTitle rgHead" onClose={() => range.view.get().open && range.close()}>
      {found && (
        <>
          <div className="rgTop">
            {drawn() ? <svg className="rgBear" viewBox="-34 -88 68 93" aria-hidden="true"><use href="#art-bear" /></svg> : null}
            <div>
              <small id="rgTitle">
                {t("rgTitle", {
                  job: title,
                  first: range.dayText(found.first, found.last),
                  last: range.dayText(found.last, found.first),
                })}
              </small>
              <h3 id="rgHead" className={found.status === "failed" ? "rgFailed" : ""} role="status">{headline(found)}</h3>
              {found.status === "done" ? null : <p className="rgSub">{t("rgKeeps")}</p>}
            </div>
          </div>
          <div className="rgBar" aria-hidden="true" data-many={found.days.length > 31 || undefined}>
            {found.days.map(day => <i key={day.date} data-status={day.status} />)}
          </div>
          <div className="rgDays">
            <table>
              <thead>
                <tr>
                  <th scope="col" colSpan={2}>{t("rdName")}</th>
                  <th scope="col">{t("status")}</th>
                  <th scope="col"><span className="rgHidden">{t("rgSaid")}</span></th>
                  <th scope="col">{t("rgRows")}</th>
                </tr>
              </thead>
              <tbody>
                {found.days.map(day => (
                  <tr key={day.date} data-date={day.date} data-status={day.status}>
                    <td><DayIcon status={day.status} /></td>
                    <td className="rgDate"><b>{range.dayText(day.date, found.first)}</b> <span>{weekday(day.date)}</span></td>
                    <td className="rgState">{words(day)}</td>
                    <td className="rgDetail">{detail(day, found.first)}</td>
                    <td className="num">{day.rows == null ? "" : num(day.rows) + t(day.rows === 1 ? "row" : "rows")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {error && <p className="rgFailed" role="alert">{error}</p>}
          <div className="rgFoot">
            <span>{running ? t("rgStaysRunning") : ""}</span>
            {running && can("range_stop") ? (
              <button type="button" className="rgButton rgStop" id="rgStop" disabled={found.stopping} onClick={range.stop}>{t("rgStop")}</button>
            ) : null}
            {waiting && can("retry_now") ? (
              <button type="button" className="rgButton" id="rgNow" disabled={hurried === range.hurry(waiting)}
                onClick={() => range.retryNow(waiting)}>{t("rgNow")}</button>
            ) : null}
            {resume && can("range_start", { job }) ? (
              <button type="button" className="rgButton rgMain" id="rgResume" disabled={busy} onClick={range.resume}>
                {t("rgResume", { date: range.dayText(resume.date, found.first) })}
              </button>
            ) : null}
            <button type="button" className="rgButton" id="rgClose" onClick={range.close}>{t("close")}</button>
          </div>
        </>
      )}
    </dialog>,
    document.body,
  );
}
