// The run page of a job which collects: rounds, tables which are saved together
// and what a failed check found in them.
import { ruleLabel } from "../core/checks.ts";
import { fill, t } from "../core/i18n.ts";
import { can } from "../core/can.ts";
import { num } from "../core/values.ts";
import { length, rowsText } from "../jobs/model.ts";
import { FlowDraw, type Node } from "../ui/FlowDraw.tsx";
import { cards, keptBelow, replacedRows, together, type Replaced, type Round, scale } from "./collect-model.ts";
import type { Detail } from "./Run.tsx";
import { AnswerWords, askedLines, type Asked } from "../steps/collect/NewTables.tsx";

const failing = (d: Detail) => Object.entries<any>(d.steps ?? {}).flatMap(([key, s]) =>
  (s.checks ?? []).filter((c: any) => !c.ok && !c.later).map((check: any) => ({ key, step: s, check })));

/** What a load put in. A run which was killed has no totals: its saved rounds do. */
function putIn(record: any, table: string, rounds: Round[]): number | null {
  if (record?.committed != null) return record.added ?? record.committed;
  const kept = rounds.filter((r) => r.state === "saved" && r.tables?.[table]);
  return kept.length ? kept.reduce((sum, r) => sum + r.tables[table].added + r.tables[table].updated, 0) : null;
}

export const collects = (d: Detail) => !!d.flow?.some((s) => s.kind === "collect");

export function CollectView({ d, editor }: { d: Detail; editor: string | null }) {
  const steps: Record<string, any> = d.steps ?? {};
  const flow = cards(d.flow!, steps, t("apiCode"), t("checksTitle"));
  const tied = together(flow);
  const broken = failing(d);
  const running = d.going || d.status === "running";
  const rounds: Round[] = Object.values(steps).find((s) => s.rounds?.length)?.rounds ?? [];
  const loads = flow.filter((s) => s.kind === "load");
  const failedLoads = new Set(broken.map((b) => b.step.check_of ?? b.step.table));
  const put = (s: { key: string; table?: string }) => putIn(steps[s.key], s.table!, rounds);
  const saved = (s: { key: string; table?: string }) => put(s) != null;
  // Nothing new to read is no table left out.
  const empty = (s: { key: string }) => steps[s.key]?.outcome === "nothing_new";
  const earlier = rounds.filter((r) => r.state === "saved").length;
  // A run which somebody stopped says above what it kept.
  const stopped = !running && !d.stopped && d.status !== "success" && earlier > 0;
  const nodes: Node[] = flow.map((s) => {
    const record = steps[s.key];
    if (s.kind === "collect") return { ...s, note: s.rows == null ? "" : rowsText(s.rows) };
    if (s.kind === "load") {
      if (failedLoads.has(s.table) && !saved(s)) return { ...s, note: t("colCheckFailed"), bad: true };
      if (saved(s)) return { ...s, note: fill(t("colPut"), { rows: rowsText(put(s)!) }) };
      return { ...s, note: running ? t("running") : t(empty(s) ? "colNothingNew" : "colNotSaved"), off: true };
    }
    return { ...s, note: record?.rows == null ? "" : rowsText(record.rows), bad: record?.status === "failed" };
  });
  const last = [...rounds].reverse().find((r) => r.state === "saved" && r.label);
  const names = loads.map((s) => s.table!);
  const none = tied.length > 1 && !loads.some(saved) && !loads.every(empty);
  const first = loads.find((s) => replacedRows(steps[s.key]?.replaced));
  const ruler = first && !running && !none ? replacedRows(steps[first.key].replaced) : null;
  const column: Replaced | undefined = first && steps[first.key].replaced;
  // Said in values of the column where the record counts them: a block, not its rows.
  const values = ruler?.values;
  const counted = values ?? ruler;
  const position = Object.values(steps).find((s) => s.position !== undefined)?.position;
  // A run ends after its last round also where the function said there is more.
  const left = !running && d.status === "success" && Object.values(steps).some((s) => s.more);
  // Asked of the job as it is now, so only the newest run offers it.
  const kept = d.changed ? [] : [...new Map(Object.values<any>(steps).flatMap((x) => (x.new_tables ? [[x.new_tables.step, x.new_tables]] : []))).values()];
  const asked: Asked[] = d.resume?.reason !== "newer_run" && d.status !== "success" ? (d.new_tables?.length ? d.new_tables : kept) : [];
  return (
    <div id="collectRun">
      {asked.length ? (
        <section className="card colNext" id="tablesAsk">
          <h2>{t("tablesTitle")}</h2>
          {askedLines(asked).map((line) => <p key={line.text}>{line.text}</p>)}
          <AnswerWords found={asked} />
          {editor && can("save") ? <a className="bt p" href={editor}>{t("tablesChoose")}</a> : null}
        </section>
      ) : null}
      {none && !running ? (
        <div id="stoppedAt">
          <b>{t("colNoneSaved")}</b>
          <span>{broken.length ? fill(t("colFailedIn"), { tables: [...failedLoads].join(", ") }) + " " : ""}{t("colPositionStays")}</span>
        </div>
      ) : null}
      {stopped ? (
        <div id="stoppedAt">
          <b>{fill(t("colSomeSaved"), { count: num(earlier) })}</b>
          <span>{[...failedLoads].length ? fill(t("colFailedIn"), { tables: [...failedLoads].join(", ") }) + " " : ""}{last ? fill(t("colPositionAt"), { label: last.label! }) : ""}</span>
        </div>
      ) : null}
      <div className="card flowCard"><FlowDraw nodes={nodes} label={t("historyFlow")} together={tied.length > 1 ? { keys: tied, label: t("colSaved") } : undefined} /></div>
      {counted && column && counted.again + counted.fresh > 0 ? (
        <section className="card colSum">
          <p><b>{values
            ? fill(t(values.again ? "colRedidValues" : "colPutValues"), { column: column.column, again: num(values.again), fresh: num(values.fresh) })
            : fill(t(counted.again ? "colRedid" : "colPutNew"), { again: rowsText(counted.again), fresh: rowsText(counted.fresh) })}</b>
            <span className="quiet">{first!.table} · {fill(t("colFrom"), { column: column.column, value: String(column.value) })}</span></p>
          <div className="colRuler" aria-hidden="true">
            {keptBelow(column) ? <i className="kept">{t("colKeptPart")}</i> : null}
            {counted.again ? <i className="again" style={{ flexGrow: 1 }}>{t("colAgain")} {num(counted.again)}</i> : null}
            {counted.fresh ? <i className="fresh" style={{ flexGrow: 2 }}>{t("colNew")} {num(counted.fresh)}</i> : null}
          </div>
          {column.lowest != null && column.highest != null ? (
            // Laid out as the ruler is, so that each value stands at its border.
            <div className="colScale">
              {scale(column, counted).map(([cls, grow, at], i, all) => (
                <span key={cls} className={cls} style={{ flexGrow: grow }}>
                  <span>{String(at)}</span>{i === all.length - 1 ? <span>{column.highest}</span> : null}
                </span>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}
      {running || none ? null : (
        <div className="colTargets">
          {loads.map((s) => {
            const record = steps[s.key], found = replacedRows(record?.replaced);
            const total: number | undefined = record?.replaced?.table_rows;
            return (
              <div key={s.key} className="card colTarget" data-table={s.table}>
                <b><i aria-hidden="true" className={empty(s) ? "quiet" : undefined}>{saved(s) ? "✓" : empty(s) ? "–" : "×"}</i>{s.table}</b>
                {found ? (
                  <dl>
                    {total != null ? <div><dt><em className="kept" />{t("colKeptPart")}</dt><dd>{num(total - record.replaced.added)}</dd></div> : null}
                    <div><dt><em className="again" />{t("colAgain")}</dt><dd>{num(found.again)}</dd></div>
                    <div><dt><em className="fresh" />{t("colNew")}</dt><dd>{num(found.fresh)}</dd></div>
                    {total != null ? <div><dt>{t("colWhole")}</dt><dd>{rowsText(total)}</dd></div> : null}
                  </dl>
                ) : <p>{saved(s) ? rowsText(put(s)!) : t(empty(s) ? "colNothingNew" : "colNotSaved")}</p>}
                {found?.removed ? <p className="quiet">{fill(t("colSwapped"), { removed: rowsText(found.removed), again: rowsText(found.again) })}</p> : null}
              </div>
            );
          })}
        </div>
      )}
      {none && !running ? (
        <div className="colTargets">
          {[...loads].sort((a) => (failedLoads.has(a.table) ? -1 : 1)).map((s) => {
            const failed = failedLoads.has(s.table);
            // A check step and the load after it both record the rule.
            const said = [...new Set(broken.filter((b) => (b.step.check_of ?? b.step.table) === s.table).map(({ check }) =>
              ruleLabel(check.rule) + " " + (check.columns ?? []).join(", ") + " · " + fill(t("colRepeatRows"), { rows: num((check.new || 0) + (check.existing || 0)) })))];
            return (
              <div key={s.key} className={"card colTarget" + (failed ? " no" : "")} data-table={s.table}>
                <b><i aria-hidden="true" className={failed ? undefined : "quiet"}>{failed ? "×" : "–"}</i>{s.table}</b>
                <p className="colWhy"><em>{t(failed ? "colCheckFailed" : "colNotSaved")}</em>
                  <span>{failed ? said.join(" · ") : fill(t("colSavedWith"), { tables: [...failedLoads].join(", ") || names.filter((x) => x !== s.table).join(", ") })}</span></p>
              </div>
            );
          })}
          {Object.entries(steps).filter(([, x]) => x.repeated?.keys.length).map(([key, { repeated }]) => (
            <section key={key} className="card colRepeated">
              <h2>{fill(t("colRepeatedKeys"), { columns: repeated.columns.join(", ") })}</h2>
              <table>
                <thead><tr>{repeated.columns.map((c: string) => <th key={c}>{c}</th>)}<th className="num">{t("colRowsWord")}</th></tr></thead>
                <tbody>
                  {repeated.keys.map((r: any, i: number) => <tr key={i}>{r.values.map((v: unknown, j: number) => <td key={j}><code title={String(v)}>{short(String(v))}</code></td>)}<td className="num">{num(r.rows)}</td></tr>)}
                </tbody>
              </table>
            </section>
          ))}
          {broken.length ? (
            <section className="card colNext">
              <h2>{t("colNext")}</h2>
              <ol><li>{t("colNext1")}</li><li>{t("colNext2")}</li><li>{t("colNext3")}</li></ol>
              {editor && can("save") ? <a className="bt" href={editor + "&fix"}>{t("colOpenCode")}</a> : null}
            </section>
          ) : null}
        </div>
      ) : null}
      {running && rounds.length ? (
        <section className="card colSum">
          <p><b>{t("colCatching")}</b><span className="quiet">{fill(t("colRoundNow"), { round: num(rounds.at(-1)!.round) })}</span></p>
          {last ? <p className="colRead">{t("posReadTo", { label: last.label! })}</p> : null}
          <Held value={position} />
          <p className="quiet">{t("colCatchNote")}</p>
        </section>
      ) : !none && last ? <section className="card colSum"><p className="colRead">{t("posReadTo", { label: last.label! })}</p><Held value={position} /></section> : null}
      {left ? <p className="notice" id="moreLeft">{t("colMoreLeft")} {t("colMoreNext")}</p> : null}
      {rounds.length > 1 || running ? <Rounds rounds={rounds} names={names} running={running} /> : null}
    </div>
  );
}

/** The stored position itself, shut until asked for. */
function Held({ value }: { value: unknown }) {
  if (value === undefined || value === null) return null;
  return <details className="colMore"><summary>{t("posValue")}</summary><pre tabIndex={0}>{JSON.stringify(value)}</pre></details>;
}

const short = (v: string) => (v.length > 20 ? v.slice(0, 8) + "…" + v.slice(-6) : v);

const SHOWN = 4;

function Rounds({ rounds, names, running }: { rounds: Round[]; names: string[]; running: boolean }) {
  if (!rounds.length) return null;
  const newest = [...rounds].reverse();
  const row = (r: Round) => (
    <tr key={r.round} data-state={running ? r.state : undefined}>
      <td>{num(r.round)}</td>
      <td>{r.state === "running" ? t(running ? "colReading" : "interrupted") : r.state === "failed" ? t("failed") : r.state === "nothing_new" ? t("colNothingNew") : r.label ?? ""}</td>
      {names.map((name) => <td key={name} className="num">{r.tables?.[name] ? num(r.tables[name].rows) : "–"}</td>)}
      <td className="num">{r.finished ? length((Date.parse(r.finished) - Date.parse(r.started)) / 1000) : "–"}</td>
    </tr>
  );
  const head = (
    <thead><tr><th>{t("colRound")}</th><th>{t("posTitle")}</th>{names.map((n) => <th key={n} className="num">{n}</th>)}<th className="num">{t("duration")}</th></tr></thead>
  );
  return (
    <section className="card colRounds">
      <table>{head}<tbody>{newest.slice(0, SHOWN).map(row)}</tbody></table>
      {newest.length > SHOWN ? (
        <details>
          <summary>{t("colFolded", { count: num(newest.length - SHOWN) })}</summary>
          <table>{head}<tbody>{newest.slice(SHOWN).map(row)}</tbody></table>
        </details>
      ) : null}
    </section>
  );
}
