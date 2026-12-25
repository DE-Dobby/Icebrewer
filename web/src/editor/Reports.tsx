// The preview report and the run history.
import { Fragment, useEffect, useRef, useState, useMemo } from "react";
import { t } from "../core/i18n";
import { numRows, phaseLabel, resumeReason, statusText, stepRows, tableSummary, uncertainTables } from "../core/outcome";
import { runDate, startRun } from "../core/run";
import { readData, request } from "../core/server";
import { action, namedStep, reviewed } from "../core/session";
import { graphKey, redraw, serialize, state } from "../core/store";
import { cellText, num, typeName } from "../core/values";
import { compact, Details, MemorySummary } from "./details";
import { commands } from "./menu";
import { resultParts } from "./Result";
import * as rd from "../core/runDateRules";
import { useEditor } from "./useEditor";

const value = (id: string) => (document.getElementById(id) as HTMLInputElement).value;
export const preview = () => {
  (document.getElementById("report") as HTMLDialogElement).close();
  action("verify", { steps: serialize(), key: value("diffKey").trim(), tolerance: value("diffTolerance"), against: value("diffJob").trim() });
};

function Table({ head, rows, right = [] }: { head: any[]; rows: any[][]; right?: number[] }) {
  const row = (values: any[], Tag: "th" | "td", key?: number) => (
    <tr key={key}>{values.map((v, i) => <Tag key={i} className={right.includes(i) ? "r" : undefined}>{v}</Tag>)}</tr>
  );
  return <div className="sc"><table><tbody>{row(head, "th", -1)}{rows.map((v, i) => row(v, "td", i))}</tbody></table></div>;
}

function Target({ d, target, nth }: { d: any; target: any; nth: number }) {
  if (!d.ok) return target.checks?.length ? <section><h3>{target.table}</h3><Details r={{ checks: target.checks }} /></section> : null;
  const schema = Object.entries<string>(target.schema || {});
  const stats: [string, any][] = [[t("now"), target.current], [t("incoming"), target.incoming], [t("afterLoad"), target.after]];
  if (target.mode == "overwrite") stats.push([t("replaced"), target.replaced]);
  const day = target.day;
  // The day table and the row chain already say all of these numbers.
  const inDays = day && [[target.current, day.now], [target.incoming, day.after], [target.after, day.after]].every(([a, b]) => a === b);
  const inputs = Object.values(target.account?.inputs || {});
  const shown = inDays && inputs.every((v) => v === target.incoming) ? { ...target.account, inputs: {} } : target.account;
  const modes: Record<string, string> = { append: t("append"), create: t("create"), overwrite: t("overwrite"), upsert: t("upsert"), replace_date: t("rdReplace") };
  const files: string[] = target.files ? (Object.values(target.files).flat() as string[]) : [];
  const Documents = resultParts.Documents;
  return (
    <section>
      <h3>{target.table} · {modes[target.mode]} {target.new_table ? "· " + t("newTable") : ""}</h3>
      {(target.summary || []).map(({ labels, note, tables, edit }: any, i: number) => (
        <div key={i} style={{ display: "contents" }}>
          {edit ? <small>{note}</small> : null}
          <div className="delta">{labels.map(([k, v]: any, j: number) => <span key={j}>{k} <b>{v}</b></span>)}</div>
          {edit ? null : <small>{note}</small>}
          {tables.length ? <details><summary>{t("diffDetails")}</summary>{tables.map(([head, rows, right]: any, j: number) => <Table key={j} head={head} rows={rows} right={right} />)}</details> : null}
        </div>
      ))}
      {Documents ? <Documents view={"preview " + target.table} record={target} id={"previewDocuments" + nth} /> : null}
      {day ? (
        <table className="rdDays"><tbody>
          <tr><th>{t("rdDay")}</th><th>{t("now")}</th><th>{t("afterLoad")}</th></tr>
          <tr><td><b>{day.date.slice(5)}</b></td><td>{numRows(day.now)}</td><td><b>{numRows(day.after)}</b></td></tr>
          <tr><td>{t("rdOtherDays")}</td><td></td><td>{t("rdUnchanged")}</td></tr>
        </tbody></table>
      ) : null}
      {schema.length ? (
        <details>
          <summary>{t("batchPreview")}</summary>
          <div className="sc"><table><tbody>
            <tr>{schema.map(([key, type]) => <th key={key}>{key}<br /><small>{typeName(type)}</small></th>)}</tr>
            {(target.preview || []).map((row: any, i: number) => <tr key={i}>{schema.map(([key]) => <td key={key}>{cellText(compact(key, row[key]))}</td>)}</tr>)}
          </tbody></table></div>
        </details>
      ) : null}
      {inDays ? null : <div className="stats">{stats.map(([label, v]) => <span key={label}>{label} <b>{num(v)}</b></span>)}</div>}
      {target.status === "no_new_files" ? <p>{t("noNewFiles")}</p> : target.files ? (
        <details><summary>{t("selectedFiles")} ({num(files.length)})</summary>{files.map((path, i) => <div key={i} style={{ overflowWrap: "anywhere" }}>{path}</div>)}</details>
      ) : null}
      <Details r={{ ...target, account: shown, changes: [] }} />
      {target.duplicates?.length ? <p className="error">{t("duplicates")} · {target.duplicates.join(", ")}</p> : null}
      {Object.keys(target.differences || {}).length
        ? t("differences") + " " + Object.entries<any>(target.differences).map(([column, v]) => column + " · " + (v.incoming ?? "—") + " → " + (v.target ?? "—")).join(", ")
        : null}
    </section>
  );
}

export function ReportDialog() {
  const s = useEditor();
  const ref = useRef<HTMLDialogElement>(null);
  const d = s.report;
  useEffect(() => {
    if (d && !ref.current!.open) ref.current!.showModal();
  }, [d]);
  // The line under the graph, as it was when the preview came.
  const unused = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (d && !d.failed) unused.current!.textContent = document.getElementById("unused")?.textContent ?? "";
  }, [d]);
  // The old page drew each answer anew: what was unfolded in the last one is folded again.
  const answer = useRef(0);
  useMemo(() => answer.current++, [d]);
  const failed = d && (d.failed ? [d.failed] : d.errors);
  const bad = !!failed?.length;
  const loadNow = () => {
    ref.current!.close();
    if (state.liveRun) {
      state.following = true;
      state.alert = t("jobRunning");
      return redraw();
    }
    if (state.previewGraph !== graphKey()) {
      state.notice = t("stale");
      return redraw();
    }
    // The successful preview shows the current destinations and modes.
    if (state.review) reviewed();
    startRun(false, document.getElementById("loadNow"));
  };
  return (
    <dialog id="report" ref={ref} onClose={() => { if (document.activeElement === document.body) (document.getElementById("flowDetails") ?? document.getElementById("verify"))?.focus(); }}>
      <div className="ih" data-bar="">
        <b id="previewTitle">{t(bad ? "previewFailed" : "notLoaded")}</b><span className="sp"></span>
        <button className="bt" id="closeReport" onClick={() => ref.current!.close()}>{t("close")}</button>
        <small id="readAgain" hidden={bad}>{t("readAgain")}</small>
        <button className="bt p" id="loadNow" aria-describedby="readAgain" hidden={bad} disabled={bad || s.busy} onClick={loadNow}>{t("run")}</button>
      </div>
      <div id="unusedPreview" ref={unused}></div>
      {s.runDate && runDate.preview && d && !d.failed ? (
        <div id="rdPreview">
          <label htmlFor="rdPreviewDate">{t("rdName")}</label>
          <input id="rdPreviewDate" type="date" min="0001-01-01" max="9999-12-31" key={runDate.preview} defaultValue={runDate.preview} onChange={(e) => {
            const value = e.currentTarget.value;
            if (!value || value === runDate.preview) return;
            runDate.previewChoice = value;
            preview();
          }} />
          <span className="mu" role="status">{[rd.weekday(runDate.preview), rd.loadedText(runDate.preview, d.run_date?.previous, rd.loadModes())].filter(Boolean).join(" · ")}</span>
        </div>
      ) : null}
      <div id="previewErrors" role="alert">
        {failed?.map((error: string, i: number) => <p key={i} className="error">{namedStep(error).error}</p>)}
      </div>
      <p id="previewRepeated" className="warn" hidden={!d?.repeated_appends?.length}>{t("previewRepeated")}</p>
      <p id="previewReload" className="warn" hidden={!s.review}>{t("fileReloaded")}</p>
      <details hidden={bad}>
        <summary>{t("diffOptions")}</summary>
        <div className="options">
          <label>{t("mergeKeys")}<input id="diffKey" /></label>
          <label>{t("tolerance")}<input id="diffTolerance" type="number" min="0" step="any" defaultValue="0" /></label>
          <label>{t("baselineJob")}<input id="diffJob" /></label>
          <button className="bt" id="diffAgain" onClick={preview}>{t("preview")}</button>
        </div>
      </details>
      <div id="targets" key={answer.current}>
        {d && !d.failed ? Object.values<any>(d.targets).map((target, nth) => <Target key={target.table + nth} d={d} target={target} nth={nth} />) : null}
        {d && !d.failed ? Object.entries<any>(d.results).filter(([k, r]) => r.raw_status || r.account?.embedded != null || r.account?.pieces != null || (!r.table && r.account?.warnings?.length) || r.account?.renamed || s.N[k]?.t == "union").map(([k, r]) => (
          <div key={k} style={{ display: "contents" }}>
            <h4>{s.N[k]?.n || k}</h4>
            <Details r={r} />
            {r.account?.pieces ? r.preview.slice(0, 3).map((p: any, i: number) => <p key={i}>{p.text}</p>) : null}
          </div>
        )) : null}
      </div>
    </dialog>
  );
}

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
      runDate.previewChoice = (state.runDate && day) || null;
      action("verify", { steps: serialize() });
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
            {s.runDate && day ? <button className="bt" onClick={() => { ref.current!.close(); runDate.previewChoice = day; action("verify", { steps: serialize() }); }}>{t("preview")}</button> : null}
          </>
        )}
      </div>
    </dialog>
  );
}
export const logOpener = { open: (_run?: any) => {} };
