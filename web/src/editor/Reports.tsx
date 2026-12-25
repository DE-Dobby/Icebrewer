// The run history.
import { Fragment, useRef, useState } from "react";
import { t } from "../core/i18n";
import { numRows, phaseLabel, resumeReason, statusText, stepRows, tableSummary, uncertainTables } from "../core/outcome";
import { readData, request } from "../core/server";
import { state } from "../core/store";
import { num } from "../core/values";
import { open as openPreview } from "../flow/state";
import { Details, MemorySummary } from "./details";
import { commands } from "./menu";
import { useEditor } from "./useEditor";

const when = (value: string) => new Date(value).toLocaleString(document.documentElement.lang);

export function LogDialog() {
  const s = useEditor();
  const ref = useRef<HTMLDialogElement>(null);
  const [past, setPast] = useState<{ d: any; r: any } | null>(null);
  const [said, setSaid] = useState("");
  // Counts the askings and the openings: a late run is not shown over them.
  const asked = useRef(0);
  const show = async (r: any) => {
    if (!r) return;
    const mine = ++asked.current;
    try {
      const d = await readData(await request("past", { job: state.job, run_id: r.run_id }));
      if (d.error) throw Error(d.error);
      if (mine !== asked.current) return;
      setSaid("");
      setPast({ d, r });
    } catch (e: any) {
      // Over the list, so that the run can be chosen again.
      if (mine === asked.current) setSaid(e.message);
    }
  };
  const open = (run?: any) => {
    asked.current++;
    setPast(null);
    setSaid("");
    if (!ref.current!.open) ref.current!.showModal();
    show(run);
  };
  commands.logs = () => open();
  logOpener.open = open;
  const d = past?.d, day = d && (d.run_date || past!.r.run_date);
  const failed = d ? Object.entries<any>(d.steps).filter(([, x]) => x.status === "failed").map(([k]) => s.N[k]?.n || k) : [];
  const tableRows = (tables: any[]) => (tables || []).map((x, i) => {
    const parts = [x.table];
    if (x.rows != null) parts.push(t("rowCount") + " " + numRows(x.rows));
    else if (x.status) parts.push(phaseLabel(x));
    for (const [key, title] of [["added", t("inserted")], ["updated", t("rowsUpdated")], ["deleted", t("deleted")]])
      if (x[key] != null) parts.push(title + " " + numRows(x[key]));
    return <Fragment key={i}><br />{parts.join(" · ")}</Fragment>;
  });
  // The past run keeps no example values. Preview reads them again, for that run's date.
  const readExamples = (
    <button className="bt" disabled={(document.getElementById("verify") as HTMLButtonElement | null)?.disabled} onClick={() => {
      ref.current!.close();
      openPreview(undefined, (state.runDate && day) || null);
    }}>{t("preview")}</button>
  );
  return (
    <dialog id="log" ref={ref}>
      <div className="ih" data-bar="">
        <h3>{t("runHistory")}</h3><span className="sp"></span>
        <button className="bt" id="closeLog" onClick={() => ref.current!.close()}>{t("close")}</button>
      </div>
      <div id="logbody">
        {said ? <p className="logFailed" role="alert">{said}</p> : null}
        {!past ? (
          <>
            {s.runs.length ? s.runs.map((r: any, i: number) => (
              <button key={r.run_id} className="bt" data-index={i} onClick={() => show(r)}>
                {r.run_date ? <><b>{t("rdName")} {r.run_date}</b> · </> : null}
                {when(r.started)} · {statusText(r.status)}{r.interrupted ? " · " + t("interruptedReason") : ""} · {num(r.duration)}{t("sec")}
                <MemorySummary m={r.memory} />
                {tableRows(r.tables)}
              </button>
            )) : t("never")}
            {s.runs.some((r: any) => r.run_date) ? <p className="mu">{t("rdHistoryNote")}</p> : null}
          </>
        ) : (
          <>
            {failed.length ? <p className="logFailed">{t("failed")}: {failed.join(", ")}</p> : null}
            {day ? <p><b>{t("rdName")} {day}</b></p> : null}
            {tableSummary(d)} {uncertainTables(d)} {["partial", "failed", "interrupted"].includes(d.status) ? resumeReason(d.resume) : ""}
            <MemorySummary m={d.memory || past.r.memory} />
            <div className="sc"><table><tbody>
              <tr><th>{t("step")}</th><th>{t("status")}</th><th className="r">{t("rowCount")}</th><th className="r">{t("duration")}</th></tr>
              {Object.entries<any>(d.steps).map(([k, x]) => (
                <tr key={k} className={x.status === "failed" ? "failedRow" : undefined}>
                  <td>{s.N[k]?.n || k}<Details r={x} examples={readExamples} /></td>
                  <td>{x.status === "skipped" && !d.tables_total ? statusText("skipped") : phaseLabel(x)} {x.error || ""}</td>
                  <td className="r">{num(stepRows(x))}</td>
                  <td className="r">{num(x.duration)}{t("sec")}</td>
                </tr>
              ))}
            </tbody></table></div>
            {s.runDate && day ? <button className="bt" onClick={() => { ref.current!.close(); openPreview(undefined, day); }}>{t("preview")}</button> : null}
          </>
        )}
      </div>
    </dialog>
  );
}
export const logOpener = { open: (_run?: any) => {} };
