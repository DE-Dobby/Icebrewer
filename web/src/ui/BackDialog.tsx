// What going back would do, asked about before it does: on the page of a table
// and at the button of the editor.
import { useEffect, useRef, useState } from "react";
import type { Dropped, Plan } from "../care/model.ts";
import { figure } from "../core/figure.tsx";
import { t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { day } from "../jobs/model.ts";
import { signed } from "../care/model.ts";
import "./back.css";

export const time = (at: Date) =>
  day(at) + " " + at.toLocaleTimeString(document.documentElement.lang, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

export const fill = (text: string, values: Record<string, string>) =>
  text.replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);

export const numeric = (type: string) => /^(int|long|float|double|decimal)/.test(type);

/** A plan with nothing to say but the one table: a question of one sentence does. */
export const plain = (plan: Plan) =>
  plan.tables.length === 1 && !plan.asks && ![plan.missing, plan.added, plan.stays, plan.gone, plan.others].some(part => part.length);

const at = (ms: number) => time(new Date(ms));

/** Whether one of the tables was written since ``was`` was asked. */
export const written = (was: Plan, now: Plan) => {
  const stamp = (plan: Plan) => JSON.stringify(plan.tables.map(x => [x.table, x.current]));
  return stamp(was) !== stamp(now);
};

/** Why this point cannot be gone back to, and which one can. */
function Refused({ plan }: { plan: Plan }) {
  const works = plan.works.map(p => at(p.time));
  return (
    <div className="warn" role="alert">
      {plan.added.map(a => <p key={a.table}>{fill(t("rollbackAdded"), { table: a.table, time: at(a.time) })}</p>)}
      {plan.missing.length > 0 && <p>{fill(t("rollbackMissing"), { tables: plan.missing.join(", ") })}</p>}
      {works.length ? <p>{fill(t("rollbackEarliest"), { time: works[0] })}</p> : <p>{t("rollbackNoPoint")}</p>}
      {plan.missing.length > 0 && works.length > 1 && <p>{fill(t("rollbackWorks"), { points: works.slice(-5).join(", ") })}</p>}
    </div>
  );
}

/** ``rows`` reads what would leave one table. ``error`` is what the last try
 * said: the dialog stays with it. While it is open, ``again`` asks once more,
 * and ``onMeanwhile`` takes the plan of tables which were written since. */
export function BackDialog({ plan, busy, error, rows, again, onMeanwhile, onGo, onClose }: {
  plan: Plan;
  busy: boolean;
  error: string;
  rows: (table: string, snapshot: string) => Promise<Dropped>;
  again: () => Promise<Plan>;
  onMeanwhile: (plan: Plan) => void;
  onGo: () => void;
  onClose: () => void;
}) {
  const box = useRef<HTMLDialogElement>(null);
  const [dropped, setDropped] = useState<Record<string, Dropped> | null>(null);
  const [ticked, setTicked] = useState(false);
  const shown = useRef(plan);
  useEffect(() => {
    shown.current = plan;
    // Another plan is another question: what was seen and agreed to was of the old one.
    setDropped(null);
    setTicked(false);
    if (!box.current?.open) box.current?.showModal();
  }, [plan]);

  const latest = useRef({ busy, again, onMeanwhile });
  latest.current = { busy, again, onMeanwhile };
  useEffect(() => {
    const timer = setInterval(async () => {
      if (latest.current.busy || document.hidden) return;
      // A server which is gone is named by the page already.
      const now = await latest.current.again().catch(() => null);
      if (now && !latest.current.busy && written(shown.current, now)) latest.current.onMeanwhile(now);
    }, 3000);
    return () => clearInterval(timer);
  }, []);

  async function showDropped() {
    if (dropped) return setDropped(null);
    const found: Record<string, Dropped> = {};
    setDropped(found);
    for (const one of plan.tables) {
      try {
        found[one.table] = await rows(one.table, one.target);
      } catch (e) {
        found[one.table] = { error: (e as Error).message };
      }
      if (shown.current !== plan) return;
      setDropped({ ...found });
    }
  }

  const count = (n: number | null) => (n == null ? "–" : fill(t("tablesRowsNow"), { count: num(n) }));
  const delta = (now: number | null, then: number | null) =>
    now == null || then == null || now === then ? null : signed(then - now, num(Math.abs(then - now)));
  const refused = plan.missing.length > 0 || plan.added.length > 0;
  const many = plan.tables.length > 1;
  const jobs = plan.pauses.join(", ");
  return (
    <dialog ref={box} className="back" id="backDialog" aria-labelledby="backTitle" onClose={onClose}>
      <div className="backBody">
        <h2 id="backTitle">{fill(t("tablesBackTitle"), { time: at(plan.tables[0].time) })}</h2>
        {refused ? <Refused plan={plan} /> : (
          <>
            <p className="quiet">{t(many ? "tablesBackTogether" : "tablesBackAlone")}</p>
            <table className="moves">
              <tbody>
                {plan.tables.map(x => (
                  <tr key={x.table} data-moves={x.table}>
                    <th scope="row">{x.table}</th>
                    <td>{count(x.rows)} → <b>{count(x.then)}</b> <span className="down">{delta(x.rows, x.then)}</span></td>
                  </tr>
                ))}
                {plan.positions.map(p => (
                  <tr key={p.step} data-position={p.step}>
                    <th scope="row">{t("tablesPosition") + (plan.positions.length > 1 ? " · " + p.step : "")}</th>
                    <td>{p.now ?? "–"} → <b>{p.then ?? "–"}</b></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
        {plan.others.length > 0 && !refused && (
          <div className="others">
            <p className="warn">{t("rollbackOthers")}</p>
            <ul>
              {plan.others.map((o, i) => (
                <li key={i}>{fill(t(o.job ? "rollbackOtherLine" : "rollbackOtherNoJobLine"), { table: o.table, job: o.job ?? "", time: at(o.time), rows: num(o.rows) })}</li>
              ))}
            </ul>
          </div>
        )}
        {!refused && (plan.positions.some(p => p.then) || jobs || plan.asks || plan.stays.length > 0 || plan.gone.length > 0) && (
          <div className="next">
            {plan.positions.filter(p => p.then).map(p => <p key={p.step}>{fill(t("tablesNextFrom"), { then: p.then! })}</p>)}
            {plan.asks && <p>{t("rollbackAsks")}</p>}
            {plan.renamed.map(r => <p key={r.step} data-renamed={r.step}>{fill(t("rollbackWas"), r)}</p>)}
            {jobs && <p>{fill(t(plan.airflow ? "tablesAirflow" : "tablesPauses"), { jobs })}</p>}
            {plan.stays.length > 0 && <p>{fill(t("tablesStays"), { tables: plan.stays.join(", ") })}</p>}
            {plan.gone.length > 0 && <p>{fill(t("careNoTable"), { table: plan.gone.join(", ") })}</p>}
          </div>
        )}
        {dropped && !refused && plan.tables.map(x => {
          const found = dropped[x.table];
          return (
            <section key={x.table} className="dropped" data-dropped={x.table}>
              <h3>
                {x.table}
                <span className="quiet">
                  {!found ? t("tablesReading")
                    : found.error ? found.error
                    : found.too_many ? fill(t("tablesTooMany"), { count: num(found.too_many) })
                    : fill(t("tablesDroppedCount"), { count: num(found.count!) })}
                </span>
              </h3>
              {!!found?.values?.length && (
                <div className="scroll">
                  <table>
                    <thead><tr>{found.columns!.map(c => <th key={c}>{c}</th>)}</tr></thead>
                    <tbody>{found.values.map((row, i) => <tr key={i}>{row.map((v, j) => <td key={j} title={v ?? undefined}>{v == null ? "NULL" : numeric(found.types![j]) ? figure(found.columns![j], v) : v}</td>)}</tr>)}</tbody>
                  </table>
                </div>
              )}
            </section>
          );
        })}
      </div>
      {error && <p className="warn said" role="alert">{error}</p>}
      {plan.others.length > 0 && !refused && (
        <label className="tick">
          <input type="checkbox" id="backTick" checked={ticked} onChange={e => setTicked(e.currentTarget.checked)} />
          {t("rollbackTick")}
        </label>
      )}
      <div className="foot">
        {!refused && <button type="button" className="link" id="showDropped" aria-expanded={!!dropped} onClick={() => void showDropped()}>{t("tablesDropped")}</button>}
        <span className="sp" />
        <button type="button" className="bt" onClick={() => box.current?.close()}>{t("tablesCancel")}</button>
        <button type="button" className="bt p" id="backAll" disabled={busy || refused || (plan.others.length > 0 && !ticked)} onClick={onGo}>
          {plan.tables.length === 2 ? t("tablesBackTwo") : plan.tables.length > 2 ? fill(t("tablesBackMany"), { count: num(plan.tables.length) }) : t("tablesGoBack")}
        </button>
      </div>
    </dialog>
  );
}
