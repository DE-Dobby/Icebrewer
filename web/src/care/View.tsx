// What a table holds: how it is made, its snapshots, checks and first rows,
// and the tables of the project on the left side.
import { useEffect, useRef, useState } from "react";
import { can, mayOpen } from "../core/can.ts";
import { figure } from "../core/figure.tsx";
import { t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { returnFocus } from "../core/focus.ts";
import { day, rowsText } from "../jobs/model.ts";
import { BackDialog, fill, numeric, time } from "../ui/BackDialog.tsx";
import { ExportBar } from "../ui/ExportBar.tsx";
import { FlowDraw, type Node } from "../ui/FlowDraw.tsx";
import { Shape } from "../ui/Shape.tsx";
import { clock, leading, signed } from "./model.ts";
import type { CheckResult, Filter, Rows, Snapshot, View } from "./model.ts";
import { cancelChoice, choose, loading, loadNow } from "./load.ts";
import * as page from "./state.ts";

/** Whether the newest load of a table went wrong. One which did not run did not. */
export const loadFailed = (status: string | null | undefined) =>
  status === "failed" || status === "partial" || status === "interrupted";

export function Tree() {
  const { tree, search } = page.store.use();
  const found = tree?.tables.filter(x => x.table.toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  const spaces = [...new Set(found.map(x => x.table.slice(0, x.table.lastIndexOf("."))))];
  return (
    <nav className="tree" aria-label={t("tablesList")}>
      <input type="search" id="tableSearch" aria-label={t("tablesFind")} placeholder={t("tablesFind")} value={search} onChange={e => page.search(e.currentTarget.value)} />
      <a className="all" href="/care" aria-current={page.table === null ? "page" : undefined}>{t("tablesAll")}</a>
      {spaces.map(space => (
        <div key={space}>
          <h2><Glyph kind="db" />{space}</h2>
          <ul>
            {found.filter(x => x.table.slice(0, x.table.lastIndexOf(".")) === space).map(x => (
              <li key={x.table}>
                <a href={page.tableHref(x.table, page.table === null ? "data" : page.tab)} title={x.table} aria-current={x.table === page.table ? "page" : undefined}>
                  <Glyph kind="load" />
                  <span>{x.table.slice(space.length + 1)}</span>
                  {loadFailed(x.status) ? <i role="img" aria-label={t("tablesLoadFailed")} title={t("tablesLoadFailed")} /> : null}
                </a>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {tree?.capped ? <p className="quiet">{t("tablesCapped")}</p> : null}
    </nav>
  );
}

const Glyph = ({ kind }: { kind: string }) => (
  <svg className="glyph" viewBox="0 0 16 16" aria-hidden="true"><use href={"#kind-" + kind} /></svg>
);

function LoadNow({ jobs, running }: { jobs: string[]; running: boolean }) {
  const { choices, busy, run, said, failed } = loading.use();
  return (
    <span className="loadNow">
      <button type="button" className="bt p" id="loadNow" aria-haspopup={jobs.length > 1 || undefined} aria-expanded={jobs.length > 1 ? !!choices : undefined}
        disabled={busy || running} onClick={(e) => { if (choices) return cancelChoice(); returnFocus(e.currentTarget); void loadNow(jobs); }}>
        {busy && run ? t("running") : "▷ " + t("tablesLoadNow")}
      </button>
      {choices && (
        <ul className="card loadChoice" aria-label={t("tablesLoadWhich")}>
          <li className="quiet">{t("tablesLoadWhich")}</li>
          {choices.map(j => (
            <li key={j.id}><button type="button" data-job={j.id} onClick={() => void choose(j.id)}>{j.name}</button></li>
          ))}
        </ul>
      )}
      {said && (
        <span className={"loadSaid" + (failed ? " bad" : "")} role="status">
          {said}
          {run && <a href={"/history?job=" + encodeURIComponent(run.job) + "&run=" + run.id}>{t("tablesSeeRun")}</a>}
        </span>
      )}
    </span>
  );
}

const runHref = (job: string, run: string) => "/history?job=" + encodeURIComponent(job) + "&run=" + run;

/** The word of the newest run of a table, where it did not load. */
export const troubled = {
  failed: ["r", "tablesFailed", "tablesLastFailed"],
  held: ["o", "tablesHeld", "tablesLastHeld"],
  stopped: ["dashed", "tablesStopped", "tablesLastStopped"],
} as const;

export const trouble = (status: string | null | undefined) =>
  status === "failed" || status === "held" || status === "stopped" ? troubled[status] : null;

export function Header() {
  const { view, preview, went, failed } = page.store.use();
  const writer = view?.writer;
  const last = writer?.last;
  const wrong = trouble(last?.status);
  // The same word the list of all tables has for this one.
  const state = last?.status === "running" ? ["o", t("running")]
    : wrong ? [wrong[0], t(wrong[1])]
    : last?.status === "not_run" ? ["dashed", t("not_run")]
    : preview?.status === "need" ? ["o", t("careNeeds")]
    : preview?.status === "skip" ? ["dashed", t("careSkip")]
    : preview || last ? ["g", t("careFine")] : null;
  const now = view?.snapshots?.find(s => s.current);
  const loaded = !view || view.missing ? []
    : [
        view.rows == null ? "" : fill(t("tablesRowsNow"), { count: num(view.rows) }),
        now?.change == null ? "" : fill(t("tablesSinceLast"), { change: signed(now.change, num(Math.abs(now.change))) }),
        !writer ? t("tablesNoJob")
          : now && !view.snapshots![0].current ? fill(t("tablesBackAt"), { job: writer.name, time: time(new Date(now.time)) })
          : writer.good ? fill(t("tablesLoadedAt"), { job: writer.name, time: time(new Date(writer.good.started)) })
          : fill(t("tablesNeverLoaded"), { job: writer.name }),
        view.partners?.length ? fill(t("tablesWith"), { tables: view.partners.join(", ") }) : "",
      ].filter(Boolean);
  const tabs: [page.Tab, string, number | undefined][] = [
    ["data", t("tablesData"), undefined],
    ["snapshots", t("careSnapshots"), view?.total],
    ["trace", t("tablesTrace"), undefined],
    ["checks", t("checksTitle"), writer ? checkSteps(view!).reduce((n, step) => n + checkRows(view!, step).length, 0) : undefined],
    ["care", t("tablesCare"), undefined],
  ];
  return (
    <div className="tableHead">
      <div className="name" data-bar="page">
        <Shape kind="load" />
        <div className="title">
          <div className="named">
            <h1 id="pageTitle" title={page.table!}>{page.table}</h1>
            {state && <span id="tableState" className={"chip " + state[0]}>{state[1]}</span>}
          </div>
          <p className="quiet" id="loaded" title={loaded.join(" · ")}>{loaded.join(" · ")}</p>
        </div>
        <span className="sp" />
        {writer && mayOpen("/") && <a className="bt" href={"/?job=" + encodeURIComponent(writer.job)}>{t("openEditor")}</a>}
        {writer && !view!.missing && can("start") && <LoadNow jobs={writer.names} running={last?.status === "running"} />}
      </div>
      {writer && last && wrong && (
        <p className={"trouble " + last.status} id="lastTry" role="status">
          <b>{fill(t(wrong[2]), { time: time(new Date(last.started)) })}</b>
          {last.reason && <span>{last.reason}</span>}
          <span className="quiet">{t("tablesKept")}</span>
          {mayOpen("/history") && <a href={runHref(writer.job, last.run_id)}>{t("tablesSeeRun")}</a>}
        </p>
      )}
      {view?.apart && <p className="trouble failed" id="apart" role="alert">{t("tablesApart")}</p>}
      {failed && <p className="trouble failed" id="backFailed" role="alert">{failed}</p>}
      {went.map(line => <p className="trouble" key={line} role="status">{line}</p>)}
      <nav className="tabs" aria-label={t("tablesTabs")}>
        {tabs.filter(([name]) => name !== "trace" || can("table_lineage")).map(([name, label, count]) => (
          <a key={name} href={page.tableHref(page.table!, name)} data-tab={name} aria-current={page.tab === name ? "page" : undefined}>
            {label}
            {count ? " " + num(count) : ""}
          </a>
        ))}
      </nav>
    </div>
  );
}

export function Flow() {
  const { view } = page.store.use();
  const writer = view?.writer;
  if (!writer) return null;
  const nodes: Node[] = leading(writer.flow, view!.table).map(s => {
    const found = writer.steps[s.key];
    const rows = found?.account?.output ?? found?.rows;
    return { ...s, note: rows == null ? "" : rowsText(rows), bad: found?.status === "failed" };
  });
  if (!nodes.length) return null;
  const editor = "/?job=" + encodeURIComponent(writer.job);
  return (
    <section className="card made">
      <div className="cardHead">
        <h2>{t("tablesMade")}</h2>
        <span className="sp" />
        {mayOpen("/") && <span className="quiet">{t("tablesMadeHint")}</span>}
      </div>
      <FlowDraw nodes={nodes} label={t("tablesMade")} href={mayOpen("/") ? () => editor : undefined} />
    </section>
  );
}

function Changed({ s }: { s: Snapshot }) {
  if (s.tidied) return <span className="quiet">{t("tablesTidied")}</span>;
  const parts: [string, string, string, number | null][] = [
    ["up", "+", "tablesAddedRows", s.added],
    ["down", "−", "tablesRemovedRows", s.deleted],
    ["", "~", "tablesUpdatedRows", s.updated],
  ];
  const shown = parts.filter(p => p[3]);
  if (!shown.length) return <>0</>;
  const say = { tablesAddedRows: t("tablesAddedRows"), tablesRemovedRows: t("tablesRemovedRows"), tablesUpdatedRows: t("tablesUpdatedRows") };
  return (
    <span className="changedRows">
      {shown.map(([kind, sign, key, n]) => (
        <span key={key} className={kind || undefined} title={fill(say[key as keyof typeof say], { count: num(n!) })}>{sign + num(n!)}</span>
      ))}
    </span>
  );
}

export function Snapshots() {
  const { view, preview, detail, rolling } = page.store.use();
  const all = view?.snapshots ?? [];
  // A table which care leaves alone is not rolled back from here either.
  const offered = can("table_rollback") && !!preview && !preview.refused && !detail?.taken && detail?.job?.state !== "running";
  const days = all.some(s => s.run_date);
  const positions = all.some(s => s.position);
  return (
    <section className="card snapshots">
      {!view ? (
        <p className="inside quiet">{t("careLoading")}</p>
      ) : !all.length ? (
        <p className="inside quiet">{t("tablesNoSnapshot")}</p>
      ) : (
        <table id="snapshots">
          <thead>
            <tr>
              <th>{t("careTime")}</th>
              {days && <th>{t("rdName")}</th>}
              <th className="num">{t("tablesChange")}</th>
              <th className="num">{t("tableRowsColumn")}</th>
              {positions && <th>{t("tablesPosition")}</th>}
              <th><span className="sr">{t("actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {all.map(s => (
              <tr key={s.id} data-snapshot={s.id}>
                <td title={clock(new Date(s.time).toISOString(), document.documentElement.lang)}>{time(new Date(s.time))}</td>
                {days && <td>{s.run_date ?? ""}</td>}
                <td className="num"><Changed s={s} /></td>
                <td className="num">{s.rows == null ? "–" : num(s.rows)}</td>
                {positions && <td>{s.position ?? ""}</td>}
                <td className="end">
                  {s.run_id && s.job && mayOpen("/history") && <a className="run" href={runHref(s.job, s.run_id)}>{t("tablesSeeRun")}</a>}
                  {s.current ? <span className="chip g">{t("tablesNow")}</span> : (
                    <>
                      <a className="bt small" data-look={s.id} href={page.tableHref(page.table!) + "&at=" + s.id}>{t("tablesLook")}</a>
                      {offered && (
                        <button type="button" className="bt small" data-back={s.id} disabled={rolling}
                          onClick={() => void page.askBack(s.id, t("tablesRollbackConfirm").replace("{time}", time(new Date(s.time))))}>
                          {t("tablesGoBack")}
                        </button>
                      )}
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!!view && view.total > all.length && <p className="inside quiet">{t("tablesNewest", { count: num(all.length), total: num(view.total) })}</p>}
    </section>
  );
}

/** Going back with several tables, or with one which has something to say. */
export function Back() {
  const { plan, planError, rolling } = page.store.use();
  if (!plan) return null;
  return (
    <BackDialog plan={plan} busy={rolling} error={planError} rows={page.droppedRows} again={page.planAgain} onMeanwhile={page.meanwhile}
      onGo={() => void page.goBack(plan)} onClose={page.closePlan} />
  );
}

const ops = ["eq", "contains", "gt", "ge", "lt", "le", "null", "notnull"] as const;

function opName(op: Filter["op"]) {
  return op === "contains" ? t("tablesContains") : op === "null" ? t("tablesEmptyValue") : op === "notnull" ? t("tablesHasValue")
    : { eq: "=", gt: ">", ge: "≥", lt: "<", le: "≤" }[op];
}

const bare = (op: Filter["op"]) => op === "null" || op === "notnull";

const filterText = (f: Filter) => [f.column, opName(f.op), bare(f.op) ? "" : f.value].filter(Boolean).join(" ");

function FilterRow({ columns }: { columns: string[] }) {
  const { filters } = page.store.use();
  const [column, setColumn] = useState("");
  const [op, setOp] = useState<Filter["op"]>("eq");
  const [value, setValue] = useState("");
  const chosen = columns.includes(column) ? column : columns[0];
  return (
    <form className="filterRow" onSubmit={e => {
      e.preventDefault();
      if (!bare(op) && value === "") return;
      page.filterBy([...filters, { column: chosen, op, value: bare(op) ? "" : value }]);
      setValue("");
    }}>
      <select aria-label={t("tablesFilterColumn")} id="filterColumn" value={chosen} onChange={e => setColumn(e.currentTarget.value)}>
        {columns.map(c => <option key={c}>{c}</option>)}
      </select>
      <select aria-label={t("tablesFilterOp")} id="filterOp" value={op} onChange={e => setOp(e.currentTarget.value as Filter["op"])}>
        {ops.map(o => <option key={o} value={o}>{opName(o)}</option>)}
      </select>
      {!bare(op) && <input aria-label={t("tablesFilterValue")} id="filterValue" placeholder={t("tablesFilterValue")} value={value} onChange={e => setValue(e.currentTarget.value)} />}
      <button type="submit" className="bt small" id="filterApply">{t("tablesApply")}</button>
    </form>
  );
}

/** What of the table the rows come from, said truly. */
function readSaid(rows: Rows, filtered: boolean) {
  const parts: string[] = [];
  if (rows.complete) parts.push(fill(t("tablesReadAll"), { total: num(rows.total ?? rows.read) }));
  else {
    parts.push(rows.total == null
      ? fill(t("tablesReadSome"), { read: num(rows.read) })
      : fill(t("tablesReadPart"), { read: num(rows.read), total: num(rows.total) }));
    if (rows.stopped) parts.push(t(rows.stopped === "time" ? "tablesBecauseTime" : rows.stopped === "rows" ? "tablesBecauseRows" : "tablesBecausePerson"));
  }
  if (filtered && rows.matched != null) parts.push(fill(t("tablesMatched"), { count: num(rows.matched) }));
  if (rows.matched == null || rows.matched > rows.values.length) parts.push(fill(t("tablesShown"), { count: num(rows.values.length) }));
  return parts.join(" · ");
}

export function Data() {
  const { view, shown, at, sort, filters, reading, refused } = page.store.use();
  const [filtering, setFiltering] = useState(false);
  const snapshots = view?.snapshots ?? [];
  const current = snapshots.find(s => s.current);
  const chosen = at ?? current?.id;
  const columns = shown?.columns ?? view?.columns ?? [];
  // Rows of another snapshot are not shown under the chosen one.
  const values = shown ? shown.values : at || sort || filters.length ? [] : view?.values ?? [];
  const asked = !!(sort || filters.length);
  return (
    <section className="card dataCard">
      <div className="cardHead">
        <h2>{t("tablesData")}</h2>
        {snapshots.length > 0 && (
          <label className="at">
            <span className="quiet">{t("tablesAt")}</span>
            <select id="at" value={chosen} onChange={e => page.showAt(e.currentTarget.value === current?.id ? null : e.currentTarget.value)}>
              {snapshots.map(s => (
                <option key={s.id} value={s.id}>{(s.current ? t("tablesNow") + " · " : "") + time(new Date(s.time)) + (s.rows == null ? "" : " · " + rowsText(s.rows))}</option>
              ))}
            </select>
          </label>
        )}
        {columns.length > 0 && <button type="button" className="bt small" id="filter" aria-expanded={filtering} onClick={() => setFiltering(!filtering)}>{t("tablesFilter")}</button>}
        <span className="sp" />
        <span className="quiet" id="readSaid" role="status">
          {reading ? t("tablesReading") : !view ? "" : shown && (asked || at) ? readSaid(shown, filters.length > 0)
            : values.length ? t("tablesFirstRows", { count: num(values.length) }) : ""}
        </span>
        {reading && <button type="button" className="bt small" id="stopRead" onClick={page.stopReading}>{t("tablesStopRead")}</button>}
      </div>
      {(filtering || filters.length > 0) && columns.length > 0 && (
        <div className="filtersBar">
          {filtering && <FilterRow columns={columns.map(c => c.name)} />}
          {filters.map((f, i) => (
            <button type="button" className="chip filtered" key={i} aria-label={fill(t("tablesRemoveFilter"), { filter: filterText(f) })} onClick={() => page.filterBy(filters.filter((_, n) => n !== i))}>
              {filterText(f)} ×
            </button>
          ))}
        </div>
      )}
      {refused && <p className="inside warn" role="alert">{refused}</p>}
      {!view ? (
        <p className="inside quiet">{t("careLoading")}</p>
      ) : (
        <div className="scroll" tabIndex={0} role="group" aria-label={t("tablesData")} aria-busy={!!reading}>
          <table id="data">
            <thead>
              <tr>
                {columns.map(c => (
                  <th key={c.name} className={numeric(c.type) ? "num" : undefined} aria-sort={sort?.column === c.name ? (sort.desc ? "descending" : "ascending") : undefined}>
                    {can("table_lineage") ? <a className="traced" title={t("lineTitle")} href={page.tableHref(page.table!, "trace") + "&column=" + encodeURIComponent(c.name)}>{c.name}</a> : c.name}
                    <button type="button" className="order" data-order={c.name} aria-label={fill(t("tablesSortBy"), { column: c.name })} onClick={() => page.orderBy(c.name)}>
                      {sort?.column !== c.name ? "↕" : sort.desc ? "↓" : "↑"}
                    </button>
                    <small>{c.type}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {values.map((row, i) => (
                <tr key={i}>
                  {row.map((value, j) => (
                    <td key={j} className={numeric(columns[j].type) ? "num" : undefined} title={value ?? undefined}>
                      {value == null ? <span className="quiet">NULL</span> : numeric(columns[j].type) ? figure(columns[j].name, value) : value}
                    </td>
                  ))}
                </tr>
              ))}
              {!values.length && !reading && !refused && (
                <tr><td colSpan={columns.length || 1} className="quiet">{t("tablesNoRows")}</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      {chosen && (
        <div className="exportLine">
          <ExportBar key={chosen} table={page.table!} snapshot={chosen} />
          {filters.length > 0 && <span className="quiet">{t("tablesExportAll")}</span>}
        </div>
      )}
    </section>
  );
}

const checkSteps = (view: View) => (view.writer ? leading(view.writer.flow, view.table).filter(s => s.kind === "chk") : []);

/** What a check step last found, or what it will check. */
type CheckRow = Omit<CheckResult, "ok"> & { ok?: boolean };
const checkRows = (view: View, step: ReturnType<typeof checkSteps>[number]): CheckRow[] => {
  const ran: CheckResult[] = view.writer!.steps[step.key]?.checks ?? [];
  return ran.length ? ran : (step.rules ?? []).map(named => ({ ...named, ok: undefined }));
};

const ruleName = (rule: string) =>
  ({
    unique: t("checksKindUnique"), not_null: t("checksKindNotNull"), values: t("checksKindValues"), range: t("checksKindRange"),
    exists_in: t("checksKindExists"), min_rows: t("checksKindMinRows"), search: t("checksKindSearch"),
  })[rule] ?? rule;

export function Checks() {
  const { view } = page.store.use();
  if (!view) return <p className="quiet">{t("careLoading")}</p>;
  const steps = checkSteps(view);
  const editor = view.writer ? "/?job=" + encodeURIComponent(view.writer.job) : "";
  if (!steps.length)
    return (
      <section className="card">
        <p className="inside quiet">{t("tablesNoChecks")}</p>
      </section>
    );
  return (
    <section className="card">
      <table id="checks">
        <thead>
          <tr><th>{t("tablesRule")}</th><th>{t("columns")}</th><th>{t("careResult")}</th></tr>
        </thead>
        <tbody>
          {steps.flatMap(step => {
            const rows = checkRows(view, step);
            return rows.map((check, i) => (
              <tr key={step.key + i}>
                <td>{ruleName(check.rule)}</td>
                <td>{(check.columns ?? []).join(", ")}</td>
                <td>
                  {check.ok === undefined ? <span className="quiet">{t("notRunYet")}</span>
                    : <span className={"chip " + (check.ok ? "g" : "r")}>{check.ok ? t("tablesPassed") : t("failed")}</span>}
                </td>
              </tr>
            ));
          })}
        </tbody>
      </table>
      {mayOpen("/") && <p className="inside"><a className="bt" href={editor}>{t("openEditor")}</a></p>}
    </section>
  );
}
