// The switch of a database step which reads only changed rows, its column, and
// how far its table has been read.
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { reach } from "../../core/graph";
import { t } from "../../core/i18n";
import { lengthText, markText, saysWhenChanged } from "../../core/incremental.ts";
import { startRun } from "../../core/run";
import { editorRead, reachesOut } from "../../core/server";
import { edit, serialize, use } from "../../core/store";
import type { Step } from "../../core/types";
import { useEditor } from "../../editor/useEditor";
import "../../styles/changed-rows.css";

interface View { columns: { name: string; kind: string }[]; until: string | null; type: string | null; mode: string | null; overlap?: number }

/** A sentence with one part in bold. */
export function Said({ text, value }: { text: string; value: string }) {
  const [before, after] = text.split("{value}");
  return <>{before}<b>{value}</b>{after}</>;
}

export function Incremental({ step, n }: { step: string; n: Step }) {
  const s = useEditor();
  const on = n.incremental !== undefined;
  const [answered, setView] = useState<{ of: string; view: View } | null>(null);
  const asked = useRef(0);
  const below = Object.keys(s.N).filter((k) => k !== step && reach(s.E, step, k));
  // What the answer is about. One of another step or table is never shown.
  const of = JSON.stringify([step, n.c.slice(0, 4).map(([, v]) => v), below.filter((k) => s.N[k].t === "load").map((k) => [s.N[k].c[0][1], s.N[k].c[1][1]])]);
  const view = answered?.of === of ? answered.view : null;
  useEffect(() => {
    const mine = ++asked.current;
    if (!on || s.busy) return;
    const later = setTimeout(async () => {
      const answer = await editorRead<View>("incremental", { steps: serialize(), key: step }).catch(() => null);
      // An older answer may come last, and a lost one leaves what was shown.
      if (mine === asked.current && answer?.columns) setView({ of, view: answer });
    }, 300);
    return () => clearTimeout(later);
    // A run or a rollback may move the mark.
  }, [of, on, s.busy]);
  const columns = view?.columns.map((c) => c.name) || [];
  if (n.incremental && !columns.includes(n.incremental)) columns.push(n.incremental);
  const number = view?.columns.find((c) => c.name === n.incremental)?.kind === "int";
  // By an id or the time a row was made, later changes are not seen. The name
  // tells which it is: a time of change may be written as a number.
  const onlyNew = !!n.incremental && !saysWhenChanged(n.incremental);
  const filtered = below.some((k) => s.N[k].t === "filt");
  const read = !!n.incremental && view?.until != null;
  return (
    <div className="fs incPanel">
      <div className={"incBox" + (on ? " on" : "")}>
        <label className="incSwitch">{t(onlyNew ? "dbFindNewRows" : "chgSwitch")}
          <input id="incremental" role="switch" type="checkbox" checked={on} onChange={(e) => {
            const checked = e.currentTarget.checked;
            flushSync(() => edit(() => {
              n.incremental = checked ? "" : undefined;
              if (!checked) n.overlap = undefined;
            }));
            document.getElementById(checked ? "incColumn" : "incremental")?.focus();
          }} />
        </label>
        {on ? (
          <>
            <label>{t("chgColumn")}
              <select id="incColumn" value={n.incremental} onChange={(e) => {
                const value = e.currentTarget.value;
                edit(() => void (n.incremental = value));
              }}>
                <option value="">{t("chgChoose")}</option>
                {columns.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            </label>
            {n.incremental ? <p id="incHelp">{t(number ? "chgHelpNumber" : "chgHelp", { column: n.incremental })}</p> : null}
            {onlyNew ? <p className="mu" id="incOnlyNew">{t("dbFindNewNote")}</p> : null}
          </>
        ) : null}
      </div>
      {/* A step which was only clicked has read nothing of its database yet. */}
      {on && !view && s.looking && reachesOut("incremental") ? (
        <button type="button" className="bt" id="incSee" onClick={use}>{t("chgSeeUntil")}</button>
      ) : null}
      {on && read ? (
        <div className="incRead">
          <p id="incUntil"><Said text={t("chgUntil")} value={markText(view!.until!, view!.type)} /></p>
          {view!.overlap ? <p id="incLate">{t("chgBack", { length: lengthText(view!.overlap) })}</p> : null}
          {view!.mode === "upsert" ? (
            <button type="button" className="bt" id="incAgain" disabled={s.busy || !!s.liveRun}
              onClick={(e) => startRun(false, e.currentTarget, undefined, false, false, true)}>{t("chgAgain")}</button>
          ) : view!.mode === "append" ? (
            // No button: every row would be added a second time.
            <p className="mu" id="incNoAgain">{t("chgAgainAppend")}</p>
          ) : null}
        </div>
      ) : null}
      {on && n.incremental ? <p className="mu" id="incStays">{t(filtered ? "chgStaysFiltered" : "chgStays")}</p> : null}
    </div>
  );
}
