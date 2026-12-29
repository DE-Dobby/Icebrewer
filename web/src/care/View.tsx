// What a table holds: how it is made, its snapshots, checks and first rows,
// and the tables of the project on the left side.
import { figure } from "../core/figure.tsx";
import { t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { returnFocus } from "../core/focus.ts";
import { day, rowsText } from "../jobs/model.ts";
import { FlowDraw, type Node } from "../ui/FlowDraw.tsx";
import { Shape } from "../ui/Shape.tsx";
import { clock, leading, signed } from "./model.ts";
import type { CheckResult, Snapshot, View } from "./model.ts";
import { cancelChoice, choose, loading, loadNow } from "./load.ts";
import * as page from "./state.ts";

const time = (at: Date) =>
  day(at) + " " + at.toLocaleTimeString(document.documentElement.lang, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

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
                <a href={page.tableHref(x.table, page.table === null ? "overview" : page.tab)} title={x.table} aria-current={x.table === page.table ? "page" : undefined}>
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

export function Header() {
  const { view, preview } = page.store.use();
  const writer = view?.writer;
  const last = writer?.last;
  const current = view?.snapshots?.find(s => s.current);
  // The same word the list of all tables has for this one.
  const state = last?.status === "running" ? ["o", t("running")]
    : loadFailed(last?.status) ? ["r", t("filterAttention")]
    : last?.status === "not_run" ? ["dashed", t("not_run")]
    : preview?.status === "need" ? ["o", t("careNeeds")]
    : preview?.status === "skip" ? ["dashed", t("careSkip")]
    : preview || last ? ["g", t("careFine")] : null;
  const loaded = writer ? [t("tablesLoadedBy", { job: writer.name }), last ? time(new Date(last.started)) : t("never")].join(" · ") : view ? t("tablesNoJob") : "";
  const tabs: [page.Tab, string, number | undefined][] = [
    ["overview", t("tablesOverview"), undefined],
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
        <div>
          <h1 id="pageTitle" title={page.table!}>{page.table}</h1>
          <p className="quiet" title={loaded}>{loaded}</p>
        </div>
        {state && <span id="tableState" className={"chip " + state[0]}>{state[1]}</span>}
        </div>
        <span className="sp" />
        {view && !view.missing && view.rows != null && (
          <div className="count">
            <b>{rowsText(view.rows)}</b>
            {current?.change != null && <span className={current.change > 0 ? "up" : undefined}>{t("tablesSinceLast", { change: signed(current.change, num(Math.abs(current.change))) })}</span>}
          </div>
        )}
        {writer && <a className="bt" href={"/?job=" + encodeURIComponent(writer.job)}>{t("openEditor")}</a>}
        {writer && !view!.missing && <LoadNow jobs={writer.names} running={last?.status === "running"} />}
      </div>
      <nav className="tabs" aria-label={t("tablesTabs")}>
        {tabs.map(([name, label, count]) => (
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
        <span className="quiet">{t("tablesMadeHint")}</span>
      </div>
      <FlowDraw nodes={nodes} label={t("tablesMade")} href={() => editor} />
    </section>
  );
}

function goBack(snapshot: Snapshot) {
  if (confirm(t("tablesRollbackConfirm", { time: time(new Date(snapshot.time)) }))) void page.rollback(snapshot.id);
}

export function Snapshots({ short }: { short?: boolean }) {
  const { view, preview, detail, rolling } = page.store.use();
  const all = view?.snapshots ?? [];
  const shown = short ? all.slice(0, 5) : all;
  // A table which care leaves alone is not rolled back from here either.
  const can = !!preview && !preview.refused && !detail?.taken && detail?.job?.state !== "running";
  const days = shown.some(s => s.run_date);
  return (
    <section className="card snapshots">
      <div className="cardHead">
        <h2>{t("careSnapshots")}</h2>
        <span className="sp" />
        {short && all.length > shown.length && <a href={page.tableHref(page.table!, "snapshots")}>{t("tablesAllSnapshots", { count: num(view!.total) })}</a>}
      </div>
      {!view ? (
        <p className="inside quiet">{t("careLoading")}</p>
      ) : !shown.length ? (
        <p className="inside quiet">{t("tablesNoSnapshot")}</p>
      ) : (
        <table id="snapshots">
          <thead>
            <tr>
              <th>{t("careTime")}</th>
              {days && <th>{t("rdName")}</th>}
              <th className="num">{t("tablesChange")}</th>
              <th className="num">{t("tableRowsColumn")}</th>
              <th><span className="sr">{t("actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.map(s => (
              <tr key={s.id} data-snapshot={s.id}>
                <td title={clock(new Date(s.time).toISOString(), document.documentElement.lang)}>{time(new Date(s.time))}</td>
                {days && <td>{s.run_date ?? ""}</td>}
                <td className="num">{s.change == null ? "–" : signed(s.change, num(Math.abs(s.change)))}</td>
                <td className="num">{s.rows == null ? "–" : num(s.rows)}</td>
                <td className="end">
                  {s.current ? <span className="chip g">{t("tablesNow")}</span>
                    : can ? <button type="button" className="back" data-back={s.id} disabled={rolling} onClick={() => goBack(s)}>{t("tablesRollback")}</button>
                    : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!short && !!view && view.total > all.length && <p className="inside quiet">{t("tablesNewest", { count: num(all.length), total: num(view.total) })}</p>}
    </section>
  );
}

const numeric = (type: string) => /^(int|long|float|double|decimal)/.test(type);

export function Data({ short }: { short?: boolean }) {
  const { view } = page.store.use();
  const rows = view?.values.slice(0, short ? 8 : view.values.length) ?? [];
  return (
    <section className="card dataCard">
      <div className="cardHead">
        <h2>{t("tablesData")}</h2>
        {!short && view && <span className="quiet">{t("tablesFirst", { count: num(rows.length) })}</span>}
        <span className="sp" />
        {short && <a href={page.tableHref(page.table!, "data")}>{t("tablesBigger")}</a>}
      </div>
      {!view ? (
        <p className="inside quiet">{t("careLoading")}</p>
      ) : (
        <div className="scroll" tabIndex={0} role="group" aria-label={t("tablesData")}>
          <table id="data">
            <thead>
              <tr>
                {view.columns?.map(c => (
                  <th key={c.name} className={numeric(c.type) ? "num" : undefined}>
                    <a className="traced" title={t("lineTitle")} href={page.tableHref(page.table!, "trace") + "&column=" + encodeURIComponent(c.name)}>{c.name}</a>
                    <small>{c.type}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr key={i}>
                  {row.map((value, j) => (
                    <td key={j} className={numeric(view.columns[j].type) ? "num" : undefined} title={value ?? undefined}>
                      {value == null ? <span className="quiet">NULL</span> : numeric(view.columns[j].type) ? figure(view.columns[j].name, value) : value}
                    </td>
                  ))}
                </tr>
              ))}
              {!rows.length && (
                <tr><td colSpan={view.columns?.length || 1} className="quiet">{t("tablesNoRows")}</td></tr>
              )}
            </tbody>
          </table>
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
      <p className="inside"><a className="bt" href={editor}>{t("openEditor")}</a></p>
    </section>
  );
}
