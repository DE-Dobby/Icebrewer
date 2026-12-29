// The result (or snapshots) of the chosen step, in the drawer under the canvas.
import { finishInsert } from "../core/insert";
import { Empty, figure } from "../core/figure";
import { useEffect, useState, type ComponentType } from "react";
import { drawnSignature } from "../canvas/state";
import { ruleLabel } from "../core/checks";
import { fill, t } from "../core/i18n";
import { numRows, phaseLabel, rowLabel, stepRows } from "../core/outcome";
import { canResume, rowValues } from "../core/outcome";
import { request, readData, repeatedKey } from "../core/server";
import { action } from "../core/session";
import { add, redraw, state } from "../core/store";
import { B1, reach } from "../core/graph";
import { columnText } from "../core/model";
import { cellText, num } from "../core/values";
import type { Step } from "../core/types";
import { ChainOf, compact, Details, detailed } from "./details";
import { repair } from "./RunViews";
import { RunRows, runRowsKey } from "../steps/source/RunRows";

/** What the panels draw inside this tab, when they are there. */
export const resultParts: {
  Documents?: ComponentType<{ view: string; record: any; id?: string }>;
  Dedupe?: ComponentType<{ step: string; columns: string[] }>;
  Lineage?: ComponentType<{ step: string }>;
  Sample?: ComponentType<{ step: string; n: Step; rows: any[]; total: number | null | undefined; types?: Record<string, string> }>;
} = {};

/** The rows of the snapshot which was read last, for the header's sample drawer. */
let read: { id: string; rows: any[]; types?: Record<string, string> } | null = null;

export function SampleSlot({ step, n }: { step: string; n: Step }) {
  const Sample = resultParts.Sample;
  if (!Sample) return null;
  const selected = n.sn?.[state.pick ?? n.cur!];
  const sampled = n.t !== "load" || (selected && selected.id === n.record?.sample_snapshot);
  const other = !sampled && read && read.id === String(selected?.id) ? read : null;
  const rows = sampled ? n.record?.preview : other?.rows;
  if (!rows) return null;
  return <Sample step={step} n={n} rows={rows} total={selected?.rows ?? stepRows(n.record)} types={other ? other.types : n.record?.types} />;
}

/** A value of a row: a number with its thousands marked, a missing one said so. */
const rowCell = (column: string, v: unknown) =>
  v === null || v === undefined ? <Empty /> : typeof v === "number" || typeof v === "bigint" ? figure(column, String(v)) : cellText(v);

// Counts the snapshots clicked: rows which could not be read are asked again.
let picks = 0;

function SnapshotRows({ table, snapshot, asked }: { table: string; snapshot: any; asked: number }) {
  const [reply, setReply] = useState<any>(null);
  useEffect(() => {
    let current = true;
    setReply(null);
    readDataOf("snapshot_rows", { table, snapshot }).then((got) => {
      if (!current) return;
      setReply(got);
      if (!got.error) {
        read = { id: String(snapshot), rows: got.rows, types: got.types };
        redraw();
      }
    }).catch(() => current && setReply({ error: t("snapshotUnavailable") }));
    return () => void (current = false);
  }, [table, snapshot, asked]);
  const cols = Object.keys(reply?.rows?.[0] || {});
  return (
    <div className="sc" id="snapshotRows" role="status">
      {!reply ? t("snapshotLoading") : reply.error ? reply.error : !reply.rows.length ? "0" + rowLabel(0) : (
        <table>
          <tbody>
            <tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr>
            {reply.rows.map((r: any, i: number) => <tr key={i}>{cols.map((c) => <td key={c}>{rowCell(c, compact(c, r[c]))}</td>)}</tr>)}
          </tbody>
        </table>
      )}
    </div>
  );
}
const readDataOf = async (route: string, body: unknown) => readData(await request(route, body));

/** Puts Deduplicate before the table, with the repeated key filled in. */
export function DupAdd({ step, columns }: { step: string; columns: string[] }) {
  let i = state.E.findIndex((e) => e[1] === step);
  while (i >= 0 && state.N[state.E[i][0]]?.t === "chk") i = state.E.findIndex((e) => e[1] === state.E[i][0]);
  if (i < 0) return null;
  return (
    <>
      {" "}
      <button type="button" className="bt dupAdd" onClick={() => {
        const [a, b] = state.E[i];
        const key = add("dd", state.N[a].x, Math.max(B1 + 16, state.N[a].y + 120), a, { a, b, i });
        state.N[key].c[0][1] = columnText(columns);
        if (columns.length > 1) (state.N[key] as any).listKey = true;
        state.alert = "";
        redraw();
        // Its key is filled in: it goes into the line at once, not beside it.
        void finishInsert(key);
      }}>{t("dupAdd")}</button>
    </>
  );
}

const snapTime = (ms: number) =>
  new Date(ms).toLocaleString(document.documentElement.lang, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
const modeWords = (mode: string) =>
  ({ append: t("append"), create: t("create"), overwrite: t("overwrite"), upsert: t("upsert"), replace_date: t("rdReplace"), compact: t("careCompacted") } as Record<string, string>)[mode];

function ExportBar({ table, snapshot, raw }: { table: string; snapshot: string; raw: boolean }) {
  const [said, setSaid] = useState("");
  const [busy, setBusy] = useState(false);
  const download = async (format: string) => {
    setBusy(true);
    setSaid(t("exportBusy"));
    try {
      const response = await request("export", { table, snapshot, format });
      // An error may come with a good status: it is no file to save.
      if (!response.ok || response.headers.get("Content-Type") !== "application/octet-stream")
        throw Error((await readData(response)).error || t("actionError"));
      const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(response.headers.get("Content-Disposition") || "")?.[1];
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = name ? decodeURIComponent(name) : `${table}.${format === "excel" ? "xlsx" : format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      setSaid("");
    } catch (e: any) {
      setSaid(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="exportBar">
      <select id="exportFormat" aria-label={t("exportFormat")}>
        <option value="csv">{t("formatCsv")}</option>
        <option value="excel">{t("formatExcel")}</option>
        <option value="parquet">{t("formatParquet")}</option>
      </select>
      <button className="bt" id="exportTable" disabled={busy} onClick={() => download((document.getElementById("exportFormat") as HTMLSelectElement).value)}>
        {t(raw ? "exportRaw" : "exportButton")}
      </button>
      <span role="status" className="error">{said}</span>
    </div>
  );
}

function Snapshots({ step, n }: { step: string; n: Step }) {
  const p = state.pick ?? n.cur!, x = n.sn![p];
  // A snapshot keeps its number when table care has removed earlier ones.
  const time = <b>#{num(x.number ?? p + 1)} · {snapTime(x.time)}</b>;
  return (
    <>
      {state.S[step] === "already" ? <p>{t("stepAlreadyDone")}</p> : null}
      <div className="sc">
        <div className="tl">
          {n.sn!.map((s: any, i: number) => {
            const label = s.mode === "append" ? `${t("append")} · +${num(s.added)}${rowLabel(s.added)}`
              : (modeWords(s.mode) || (s.mode === "delete" ? t("deleted") : t("snapshot"))) + (s.rows == null ? "" : ` · ${t("total")} ${numRows(s.rows)}`);
            return (
              <button key={s.id} className={`sn ${[i === n.cur ? "cur" : "", i === p ? "pk" : "", i > n.cur! ? "off" : ""].join(" ")}`} data-s={i} title={String(s.id)}
                onClick={() => { picks++; state.pick = i; redraw(); }}>
                <b>#{num(s.number ?? i + 1)} · {snapTime(s.time)}</b>
                {s.run_date ? <small><b>{t("rdName")} {s.run_date}</b></small> : null}
                <small>{label}{s.new_columns ? " · " + t("ncHistory").replace("{columns}", () => s.new_columns.join(", ")) : ""}</small>
              </button>
            );
          })}
        </div>
      </div>
      <div className="ft">
        <span>
          {x.rows == null ? time : (
            <>{p === n.cur ? <>{t("current")}{time} {t("at")}</> : <>{time} {t("selected")}</>}{num(x.rows)}{x.rows === 1 ? t("rowEnd") : t("rowsEnd")}</>
          )}
        </span>
        {p === n.cur ? null : (
          <button className="bt" id="rb" onClick={() => action("rollback", { key: step, table: n.c[0][1], snapshot: x.id })}>
            {t("move")}{p < n.cur! ? t("rollback") : t("forward")}
          </button>
        )}
      </div>
    </>
  );
}

/** Why the last run stopped at this step, while the change is not yet run. */
export function PreviousError({ n }: { n: Step }) {
  return n.previousError ? <p id="priorError">{t("editedPending") + " · " + t("attempt") + " · " + n.previousError}</p> : null;
}

/** What went wrong with this step, above whatever its tab shows. */
export function ErrorLine({ step, n }: { step: string; n: Step }) {
  if (!n.error) return null;
  const Dedupe = resultParts.Dedupe || DupAdd, repeated = repeatedKey(n.error);
  return <p className="error">{n.error}{n.t === "load" && repeated ? <Dedupe step={step} columns={repeated} /> : null}</p>;
}

/** After ErrorLine of a step which the last run stopped at: what became of the tables, and how to go on. */
export function FailNote({ step, n }: { step: string; n: Step }) {
  const outcome = state.outcome;
  if (state.S[step] !== "failed" || !outcome?.tables_total || state.liveRun || state.localRun) return null;
  const loads = Object.keys(state.N).filter((k) => state.N[k].t === "load");
  const named = (keys: string[]) => keys.map((k) => state.N[k].c[0][1] || state.N[k].n);
  const written = (k: string) => ["ok", "already"].includes(state.S[k]);
  const kept = named(loads.filter((k) => !written(k))), loaded = named(loads.filter(written));
  // A table whose write is not known is said by the line below the screen.
  const known = !outcome.needs_reconciliation?.length;
  const duplicate = n.t === "chk" ? (n.record as any)?.checks?.find((c: any) => !c.ok && c.rule === "unique") : undefined;
  return (
    <div className="failNote">
      <p>
        {known && kept.length ? fill(t("failKept"), { tables: kept.join(", ") }) : null}
      </p>
      <p>{known && loaded.length ? fill(t("failLoaded"), { tables: loaded.join(", ") }) : null}</p>
      <p>{canResume() ? fill(t("failRepair"), { resume: t("resumeJob") }) : t("failRerun")}</p>
      {n.t === "chk" ? (
        <p>
          {duplicate ? <DupAdd step={step} columns={duplicate.columns} /> : null}{" "}
          <button type="button" className="bt" id="changeCheck" onClick={() => repair.step(step)}>{t("failChange")}</button>
        </p>
      ) : null}
    </div>
  );
}

export function Result({ step, n, pieces }: { step: string; n: Step; pieces?: React.ReactNode }) {
  const load = n.t === "load", status = state.S[step];
  const changed = n.t === "db" && !!n.incremental;
  // The step of which every row was asked for, where some failed its check.
  const [allOf, setAllOf] = useState("");
  let body: React.ReactNode = null;
  if (status === "blocked" && !(load && n.sn)) body = null;
  else if (status === "already" && !(load && n.sn)) body = <p>{t("stepAlreadyDone")}</p>;
  // A step stopped in the middle has no rows to show, and says why.
  else if (n.record?.stopped && !n.v && !n.sn) body = <p className="mu">{t("runStoppedStep")}</p>;
  else if (!n.v && !n.sn && !n.error && stepRows(n.record) == null && !(n.t == "split") && !changed) body = <p className="mu">{t("empty")}</p>;
  else if (n.sn) body = <Snapshots step={step} n={n} />;
  const rawCopy = !!n.raw && n.raw === n.record?.raw && n.record.snapshot != null;
  const selected = n.sn?.[state.pick ?? n.cur!];
  const showSample = !load || (selected && selected.id === n.record?.sample_snapshot);
  const current = !(selected && !selected.current);
  const Documents = resultParts.Documents, Lineage = resultParts.Lineage;
  const broken: any[] = current ? (n.record?.checks || []).filter((c: any) => !c.ok && !c.later && c.rule !== "search") : [];
  // The rows which failed the check are what is looked for, so they come first.
  const failing: any[] | undefined = broken.length ? (n.record as any)?.preview_failed : undefined;
  const all = !failing || allOf === step;
  const rows = all ? n.v : failing!.map(rowValues);
  return (
    <>
      {changed ? <RunRows key={runRowsKey(step)} step={step} n={n} /> : null}
      {/* One line above the rows: what was counted, what failed and where a column comes from. */}
      <div className="resChips">
        {failing ? (
          <>
            <button type="button" className="chip r resPick" id="rowsFailed" aria-pressed={!all} onClick={() => setAllOf("")}>
              {t("resFailed")} · {num((broken[0].new || 0) + (broken[0].existing || 0))}
            </button>
            <button type="button" className="chip resPick" id="rowsAll" aria-pressed={all} onClick={() => setAllOf(step)}>
              {t("resAll")} · {num(stepRows(n.record))}
            </button>
          </>
        ) : stepRows(n.record) != null && !load ? <span className="chip">{t("exactRows")} · {numRows(stepRows(n.record))}</span> : null}
        {broken.map((c, i) => (
          <span key={i} className="chip r">{ruleLabel(c.rule)} {(c.columns || []).join(", ")}{c.new || c.existing ? " · " + numRows((c.new || 0) + (c.existing || 0)) : ""}</span>
        ))}
        {/* The choice goes when the canvas drops its marks, when the run date is switched, and with a newer run. */}
        {Lineage ? <Lineage key={drawnSignature() + JSON.stringify([state.runDate, state.runs[0]?.run_id])} step={step} /> : null}
      </div>
      {stepRows(n.record) != null && !load && !n.v ? <small className="sampleHint">{t("sampleHint")}</small> : null}
      {/* The rows come first. What is said of them follows. */}
      {body}
      {selected && !showSample ? <SnapshotRows key={selected.id} table={n.c[0][1]} snapshot={selected.id} asked={picks} /> : null}
      {n.v && showSample && n.t != "split" ? (
        <div className="sc">
          <table>
            <tbody>
              <tr>{n.h!.map((h) => <th key={h}><button className="trace" title={t("lineTitle")}>{h}</button></th>)}</tr>
              {rows!.map((r, i) => <tr key={i}>{r.map((x, j) => <td key={j}>{rowCell(n.h![j], x)}</td>)}</tr>)}
            </tbody>
          </table>
        </div>
      ) : null}
      {pieces}
      <ChainOf step={step} />
      {load && current && (n.record?.lineage?.length || (n.sn && detailed(n.record))) ? <p><b>{t("lastRun")}</b></p> : null}
      {load && current && Documents ? <Documents view={step} record={n.record} /> : null}
      {current ? <Details r={n.record} step={step} listed={true} /> : null}
      {selected ? <ExportBar key={"export " + (rawCopy ? n.record.snapshot : selected.id)} table={rawCopy ? n.raw! : n.c[0][1]} snapshot={rawCopy ? n.record.snapshot : selected.id} raw={rawCopy} /> : rawCopy ? <ExportBar key={"export " + n.record.snapshot} table={n.raw!} snapshot={n.record.snapshot} raw={true} /> : null}
    </>
  );
}
