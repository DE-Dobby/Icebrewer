// The one question before a run which replaces a table otherwise than its last
// load did. core/run.ts asks it for every way of running.
import { useEffect } from "react";
import { fullQuestion, strip, type Change, type Days, type FullTable } from "../core/run";
import { fill, t } from "../core/i18n";
import { save } from "../core/session";
import { dirty, redraw, state } from "../core/store";
import { num } from "../core/values";
import { versionNow } from "../history/held";
import { flow, open as openPreview, sampled, show } from "../flow/state";
import { closeNow, Modal } from "./Messages";
import { useEditor } from "./useEditor";

const nodeOf = (table: string) => Object.keys(state.N).find((k) => state.N[k].t === "load" && state.N[k].n === table);

// A sample of the strip below the graph gives numbers, of the time it was read.
strip.read = (table, date, stamp) => {
  const key = nodeOf(table), r = key ? flow.steps[key] : undefined;
  if (!r || r.state !== "ok" || r.whole === false || r.current === undefined || r.after === undefined) return null;
  if (!sampled() || flow.stamp !== stamp || flow.run !== state.runs[0]?.run_id || (state.runDate && flow.day?.date !== date)) return null;
  return { before: r.current, after: r.after, at: flow.readAt };
};

/** Two long values, cut to the words around where they differ. */
function cut(before: string, after: string): string[] {
  const [a, b] = [before, after].map((text) => text.replace(/\s+/g, " ").trim());
  let same = 0;
  while (same < a.length && a[same] === b[same]) same++;
  let from = a.length > 40 || b.length > 40 ? Math.max(0, a.lastIndexOf(" ", same - 14) + 1) : 0;
  if (same - from > 30) from = same - 14; // A long word: the difference stays in sight.
  return [a, b].map((text) => (from ? "…" : "") + (text.length - from > 40 ? text.slice(from, from + 39) + "…" : text.slice(from)));
}
/** `status = 'paid'` to `status = 'cancelled'` is said as the value of status. */
const EQUALS = /^\s*"?([^"=<>!\s]+)"?\s*=\s*'([^']*)'\s*$/;

const ago = (n: number | null | undefined) =>
  n === null || n === undefined ? t("saveRunNoDate") : n === 0 ? t("rdToday") : n === 1 ? t("saveRunOneDayAgo") : fill(t("rdDaysAgo"), { n: String(n) });

function said(x: Change): string {
  if (x.kind === "date") return fill(t("saveRunDate"), { before: x.before ?? t("saveRunNoDate"), after: x.after });
  if (x.kind === "rule") return fill(t("saveRunRule"), { before: ago(x.before), after: ago(x.after) });
  const name = x.name!;
  if (x.kind === "value") {
    const a = EQUALS.exec(x.before), b = EQUALS.exec(x.after);
    const [field, before, after] = a && b && a[1] === b[1] ? [a[1], a[2], b[2]] : [x.field!, x.before, x.after];
    const [from, to] = cut(before, after);
    const shown = { name, field: field === "query" ? "SQL" : field, before: from, after: to };
    if (from !== to) return fill(t("saveRunValue"), shown);
    // The same words on both sides say nothing: say what kind of change it is.
    const bare = (text: string) => text.replace(/\s+/g, "");
    return fill(t(bare(x.before) === bare(x.after) ? "saveRunSpacing" : "stepChanged"), shown);
  }
  return fill(t(({ code: "saveRunCode", changed: "stepChanged", added: "stepAdded", removed: "stepRemoved" } as const)[x.kind]), { name });
}

const rows = (n: number, key: "saveRunRows" | "saveRunAfter") => (n === 1 ? t(key === "saveRunRows" ? "saveRunRow" : "saveRunAfterOne") : fill(t(key), { n: num(n) }));
const clock = (at: number) => new Date(at).toLocaleTimeString(document.documentElement.lang, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

function Rows({ x }: { x: FullTable }) {
  const have = x.before ?? x.current;
  const now = have === undefined || have === null ? t("saveRunReplace") : rows(have, "saveRunRows");
  return (
    <>
      {now}{" "}
      {x.numbers === "known" ? <>→ <b>{rows(x.after!, "saveRunAfter")}</b></> : <>· <b>{t(x.numbers === "counting" ? "saveRunCounting" : "saveRunUnknown")}</b></>}
      {x.at ? <small className="mu srAt">{fill(t("saveRunReadAt"), { time: clock(x.at) })}</small> : null}
    </>
  );
}

/** Why this is asked, in one sentence which is true of what is listed. */
function why(tables: FullTable[], days?: Days): string {
  if (days && days.count > 1) return fill(t("saveRunDays"), { n: days.count, date: days.last });
  if (tables.some((x) => x.reason === "changed")) return t("saveRunText");
  if (tables.some((x) => x.reason === "unknown")) return t("saveRunNotKnown");
  return t("saveRunOtherDate");
}

/** A date is one word: it does not break at its hyphens. */
function whole(text: string, date?: string) {
  if (!date) return text;
  return text.split(date).flatMap((part, i) => i ? [<span key={i} className="nb">{date}</span>, part] : [part]);
}

export function SaveRunConfirm() {
  useEditor();
  const q = fullQuestion.open;
  // showModal takes the first button: the keyboard starts on Cancel.
  const asking = !!q;
  useEffect(() => { if (asking) document.getElementById("cancelSaveRun")?.focus(); }, [asking]);
  const version = q ? versionNow() : undefined, changed = dirty();
  const next = version && changed ? version + 1 : version;
  const answer = (run: boolean, then?: () => void) => () => {
    closeNow("saveRun");
    q?.answer(run);
    then?.();
  };
  return (
    <Modal id="saveRun" aria-labelledby="saveRunTitle" aria-describedby="saveRunText" open={!!q} onClose={() => { const at = fullQuestion.open?.opener; fullQuestion.open?.answer(false); redraw(); at?.focus(); }}>
      <h3 id="saveRunTitle">{t(changed ? "saveRunTitle" : "saveRunTitleSaved")}</h3>
      <p id="saveRunText" className="mu">{q ? whole(why(q.tables, q.days), q.days?.last) : ""}</p>
      {q ? (
        <dl className="srRows">
          <div><dt>{state.title}</dt><dd>{version ? <>v{version}{next !== version ? <> → <b>v{next}</b></> : null}{q.scheduled ? " · " + fill(t("saveRunSchedule"), { n: next! }) : ""}</> : changed ? t("saveRunSaved") : t("saveRunKept")}</dd></div>
          {q.changes.length || q.first ? <div><dt>{t("saveRunChanged")}</dt><dd>{q.first ? t("saveRunFirst") : q.changes.map(said).join(" · ")}</dd></div> : null}
          {q.tables.map((x) => <div key={x.table}><dt>{x.table}</dt><dd><Rows x={x} /></dd></div>)}
          {q.tables.filter((x) => x.others.length).map((x) => (
            <div key={"o" + x.table}><dt>{t("saveRunOthers")}</dt><dd className="error">{fill(t("saveRunAlso"), { jobs: x.others.join(", "), table: x.table })}</dd></div>
          ))}
        </dl>
      ) : null}
      <div className="answers">
        <button type="button" className="tx" id="saveRunSee" hidden={!!q?.days} onClick={answer(false, () => { const key = nodeOf(q!.tables[0].table); openPreview(); if (key) show(key, "changes"); })}>{t("saveRunSee")}</button>
        <button type="button" className="bt" id="cancelSaveRun" autoFocus onClick={answer(false, () => q?.opener?.focus())}>{t("connCancel")}</button>
        <button type="button" className="bt" id="saveOnly" hidden={!changed} onClick={answer(false, () => void save())}>{t("saveRunOnly")}</button>
        <button type="button" className="bt p" id="saveAndRun" onClick={answer(true)}>{t(changed ? "saveRunNow" : "run")}</button>
      </div>
    </Modal>
  );
}
