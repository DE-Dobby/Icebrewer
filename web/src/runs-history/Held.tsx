// A run which was held back: where its rows dropped, what differs from the
// last success, what the filter left out, and what a person can do about it.
import { Fragment, useEffect, useState } from "react";
import { readData, send } from "../api/client.ts";
import { can, has } from "../core/can.ts";
import { returnFocus } from "../core/focus.ts";
import { lang, t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { FlowDraw, type Node } from "../ui/FlowDraw.tsx";
import { clockOf, stepRows } from "./model.ts";
import { stepName, type Detail } from "./Run.tsx";
import * as page from "./state.ts";

export interface HeldBack {
  table: string;
  step: string;
  rows: [number, number];
  usual: number;
  rule: "fraction" | "empty";
  tables: Record<string, { table: string; step: string; load: string }>;
}

interface Since {
  good: { run: string; at: string };
  job_changed: boolean;
  version: (number | null)[];
  sources: { step: string; rows: (number | null)[]; columns_gone: string[] | null; columns_new: string[] | null; types: string[][] | null }[];
  steps: { step: string; rows: (number | null)[] }[];
}

/** What differs from the last success, and from the last usual run where that
 * is another one. */
interface Changes extends Since {
  at: string;
  usual?: Since | null;
}

interface Dropped {
  step: string;
  cannot?: string;
  condition?: string;
  columns?: string[];
  marked?: string[];
  rows?: unknown[][];
  total?: number;
  tally?: { column: string; values: [unknown, number][]; others: number } | null;
}

const count = (n: number | null | undefined) => (n == null ? "?" : num(n));
const arrow = ([before, after]: (number | null | undefined)[]) =>
  before == null && after == null ? t("holdUnknown") : t("holdArrow", { before: count(before), after: count(after) });

/** Why this data cannot be loaded any more. */
function cannot(reason?: string | null) {
  if (reason === "newer_run") return t("holdCannot_newer");
  if (reason === "expired" || reason === "kept_data_missing") return t("holdCannot_gone");
  if (reason === "not_kept") return t("holdCannot_big");
  if (reason === "table_moved") return t("holdCannot_moved");
  return t("holdCannot_changed");
}

const unread: Record<string, () => string> = {
  changed: () => t("holdNo_changed"), gone: () => t("holdNo_gone"), new: () => t("holdNo_new"),
  version: () => t("holdNo_version"), step: () => t("holdNo_step"),
  large: () => t("holdNo_large"), stopped: () => t("holdNo_stopped"),
};

function moment(iso: string) {
  const at = new Date(iso);
  return `${at.getMonth() + 1}/${at.getDate()} ${clockOf(iso)}`;
}

/** IDs and years are written as they are, counts and sums with commas. */
// The Korean names are written as codes: a page holds no words of a language.
const PLAIN = new RegExp("id$|(^|_)(no|num|code|key|year|zip|phone)$|year|\\ubc88\\ud638|\\uc5f0\\ub3c4|\\ub144\\ub3c4|\\ucf54\\ub4dc", "i");
const cell = (column: string, value: unknown) =>
  typeof value === "number" && !PLAIN.test(column) ? value.toLocaleString("en-US", { maximumFractionDigits: 10 }) : String(value ?? "null");

function useChanges(d: Detail) {
  const [found, setFound] = useState<Changes | null>(null);
  useEffect(() => {
    let gone = false;
    const query = new URLSearchParams({ job: d.job, run: d.run_id });
    fetch("/api/run-changes?" + query, { headers: { "X-Icebrewer-Lang": lang() } })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { if (!gone) setFound(data); })
      .catch(() => {});
    return () => { gone = true; };
  }, [d.job, d.run_id]);
  return found;
}

/** Rows are read from the source when the page is opened, and kept nowhere. */
function useDropped(d: Detail) {
  const [found, setFound] = useState<Dropped | null>(null);
  const [failed, setFailed] = useState("");
  const may = can("held_rows", { job: d.job });
  const [tab] = useState(() => crypto.randomUUID());
  const asked = { job: d.job, run_id: d.run_id, tab };
  const stop = () => void send("held_rows", { ...asked, stop: true }).catch(() => {});
  useEffect(() => {
    let gone = false, done = false;
    if (may)
      send("held_rows", asked)
        .then((r) => readData<Dropped & { error?: string }>(r))
        .then((data) => { done = true; if (!gone) data.error ? setFailed(data.error) : setFound(data); })
        .catch((e) => { done = true; if (!gone) setFailed((e as Error).message); });
    // A reading which nobody waits for any more is stopped.
    return () => { gone = true; if (may && !done) stop(); };
  }, [d.job, d.run_id, may]);
  return { found, failed, asked: may, stop };
}

/** The flow of the run, with what each step gave then and at the last success. */
function Flow({ d, changes }: { d: Detail; changes: Changes | null }) {
  const held = d.held!;
  const dropped = new Set(Object.values(held.tables).map((x) => x.step));
  const loads = new Map(Object.values(held.tables).map((x) => [x.load, x.table]));
  const usual = changes?.usual ?? changes;
  const nodes: Node[] = (d.flow ?? []).map((s) => {
    const source = usual?.sources.find((x) => x.step === s.key);
    const step = usual?.steps.find((x) => x.step === s.key);
    const rows = stepRows(d.steps?.[s.key]);
    let note = rows == null ? "" : t("holdCount", { rows: num(rows) });
    if (s.kind === "load") {
      const now = loads.has(s.key) ? d.held_now?.[loads.get(s.key)!] : undefined;
      note = now == null ? t("holdUntouched") : t("holdKept", { rows: num(now) });
    } else if (source) {
      const [before, after] = source.rows;
      note = before != null && after != null && Math.abs(after - before) <= before / 10
        ? t("holdSame", { rows: num(after) }) : arrow(source.rows);
    } else if (step) note = arrow(step.rows);
    const here = dropped.has(s.key);
    return { ...s, name: s.table ?? stepName(d, s.key), note, mark: here, badge: here ? t("holdDropped") : undefined };
  });
  if (!nodes.length) return null;
  return (
    <div className="card heldFlow">
      <FlowDraw nodes={nodes} label={t("historyFlow")} />
    </div>
  );
}

/** The facts of this run against one earlier run. */
function Facts({ d, since }: { d: Detail; since: Since }) {
  const columns = (s: Since["sources"][number]) =>
    s.columns_gone == null ? t("holdUnknown")
      : [...s.columns_gone.map((n) => "−" + n), ...s.columns_new!.map((n) => "+" + n), ...s.types!.map(([n, a, b]) => `${n} ${a} → ${b}`)].join(" ")
        || t("holdSameColumns");
  return (
    <>
      <dt>{t("holdFile")}</dt>
      <dd>{!since.job_changed ? t("holdUnchanged")
        : since.version.every((n) => n != null) ? t("holdChanged") + ` (${since.version[0]} → ${since.version[1]})` : t("holdChanged")}</dd>
      {since.sources.map((s) => (
        <Fragment key={s.step}>
          <dt>{t("holdRowsOf", { name: stepName(d, s.step) })}</dt><dd>{s.rows.map(count).join(" → ")}</dd>
          <dt>{t("holdColumnsOf", { name: stepName(d, s.step) })}</dt><dd>{columns(s)}</dd>
        </Fragment>
      ))}
      {since.steps.filter((s) => s.step === d.held!.step).map((s) => (
        <Fragment key={s.step}><dt>{t("holdStepOf", { step: stepName(d, s.step) })}</dt><dd className={(s.rows[1] ?? 0) < (s.rows[0] ?? 0) ? "bad" : undefined}>{arrow(s.rows)}</dd></Fragment>
      ))}
    </>
  );
}

function ChangesCard({ d, changes, dropped, editor }: { d: Detail; changes: Changes | null; dropped: Dropped | null; editor: string | null }) {
  const { busy } = page.store.use();
  const held = d.held!;
  const step = held.step;
  const values = dropped?.tally;
  const again = () => void page.resume("start",
    { job: d.job, run_id: crypto.randomUUID().replaceAll("-", ""), revision: d.applied },
    () => page.go({ job: d.job }));
  const usual = changes?.usual;
  const between = (since: Since) => <p className="quiet">{moment(since.good.at)} ↔ {moment(changes!.at)}</p>;
  return (
    <section className="card" id="heldChanges">
      <h2>{t(usual ? "holdChangesUsual" : "holdChanges")}</h2>
      {changes ? between(usual ?? changes) : null}
      <dl>
        {changes ? <Facts d={d} since={usual ?? changes} /> : null}
        {dropped?.condition ? (
          <>
            <div className="line" />
            <dt>{t("holdCondition", { step: stepName(d, step) })}</dt><dd>{dropped.condition}</dd>
            {values ? (
              <>
                <dt>{t("holdValues", { column: values.column })}</dt>
                <dd>{[...values.values.map(([v, n]) => String(v ?? "null") + " " + num(n)), values.others ? t("holdOthers", { count: num(values.others) }) : ""].filter(Boolean).join(" · ")}</dd>
              </>
            ) : null}
          </>
        ) : null}
      </dl>
      {usual ? (
        <div id="heldSinceSuccess">
          <h3>{t("holdChanges")}</h3>
          {between(changes!)}
          <dl><Facts d={d} since={changes!} /></dl>
        </div>
      ) : null}
      <div className="acts">
        {editor && can("save") && has("ai.use") ? (
          <a className="bt" id="heldAi" href={editor + "&step=" + encodeURIComponent(step) + "&ai"}>
            <svg className="aiSpark" viewBox="0 0 24 24" aria-hidden="true"><path d="M10 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z M18 14l1 3 3 1-3 1-1 3-1-3-3-1 3-1z" /></svg>
            {t("holdAi")}
          </a>
        ) : null}
        {d.registered && can("start", { job: d.job }) ? (
          <button type="button" className="bt" id="heldAgain" disabled={busy} onClick={(e) => { returnFocus(e.currentTarget); again(); }}>{t("holdAgain")}</button>
        ) : null}
      </div>
    </section>
  );
}

function Rows({ d, found, failed, stop }: { d: Detail; found: Dropped | null; failed: string; stop: () => void }) {
  if (found?.cannot === "filter") return null;
  const name = stepName(d, d.held!.step);
  return (
    <section className="card" id="heldRows">
      <h2>{t("holdRows", { step: name })}</h2>
      {found?.rows ? <span className="quiet">{t("holdFirst", { total: num(found.total!), count: num(found.rows.length) })}</span> : null}
      {failed ? <p className="warnText">{failed}</p> : null}
      {!found && !failed ? <p className="quiet">{t("holdReading")} <button type="button" className="link" id="heldStop" onClick={stop}>{t("lineStop")}</button></p> : null}
      {found?.cannot ? <p className="quiet">{unread[found.cannot]?.()}</p> : null}
      {found?.rows ? (
        <div className="scroll" tabIndex={0}>
          <table>
            <thead><tr>{found.columns!.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
            <tbody>
              {found.rows.map((row, i) => (
                <tr key={i}>{row.map((v, j) => (
                  <td key={j} className={found.marked!.includes(found.columns![j]) ? "marked" : undefined}>{cell(found.columns![j], v)}</td>
                ))}</tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}

export function HeldView({ d, editor }: { d: Detail; editor: string | null }) {
  const { busy } = page.store.use();
  const changes = useChanges(d);
  const { found, failed, asked, stop } = useDropped(d);
  const held = d.held!;
  const now = d.held_now?.[held.table];
  const more = Object.keys(held.tables).length - 1;
  const step = stepName(d, held.step);
  const may = d.registered && can("accept_run", { job: d.job });
  return (
    <>
      <div id="held">
        <span className="chip result w">{t("held")}</span>
        <div>
          <h2>{t("holdTitle")}</h2>
          <p>
            {now == null ? t("holdNowUnknown", { table: held.table }) : t("holdNow", { table: held.table, rows: num(now) })}
            {more ? " " + t("holdMore", { count: num(more) }) : ""}
          </p>
          {d.held_refused ? <p id="heldRefused" className="warnText" role="alert">{d.held_refused}</p> : null}
          {d.accept && !d.accept.available && !d.going && !d.held_refused ? <p id="cannotAccept">{cannot(d.accept.reason)}</p> : null}
        </div>
        {may && d.accept?.available ? (
          <button type="button" className="bt" id="accept" disabled={busy || d.going} onClick={(e) => { returnFocus(e.currentTarget); void page.resume("accept_run", { job: d.job, run_id: d.run_id }); }}>
            {d.going ? t("running") : t("holdAccept")}
          </button>
        ) : null}
        {editor && can("save") ? <a className="bt p" id="repair" href={editor + "&step=" + encodeURIComponent(held.step)}>{t("holdFix", { step })}</a> : null}
      </div>
      <Flow d={d} changes={changes} />
      <div className="heldCards">
        <ChangesCard d={d} changes={changes} dropped={found} editor={editor} />
        {asked ? <Rows d={d} found={found} failed={failed} stop={stop} /> : null}
      </div>
    </>
  );
}

/** Whether this job is held when its rows drop, said under each of its runs. */
export function HoldRule({ d }: { d: Detail }) {
  const rule = d.hold_rule;
  const [open, setOpen] = useState(false);
  const [on, setOn] = useState(true);
  const [percent, setPercent] = useState("10");
  const [adding, setAdding] = useState(false);
  const [said, setSaid] = useState("");
  if (!rule) return null;
  const now = Math.round(rule.below * 1000) / 10;
  const save = async () => {
    setSaid("");
    // Only what the person changed: the rest of the rule stays as the job says.
    const changes = {
      ...(on !== rule.on ? { on } : {}),
      ...(on && Number(percent) !== now ? { below: Number(percent) / 100 } : {}),
      ...(on && adding !== rule.adding ? { adding } : {}),
    };
    if (!Object.keys(changes).length) return setOpen(false);
    try {
      const data = await readData<{ error?: string }>(await send("hold_setting", { job: d.job, ...changes }));
      if (data.error) return setSaid(data.error);
      setOpen(false);
      await page.load();
    } catch (e) {
      setSaid((e as Error).message);
    }
  };
  return (
    <form id="holdRule" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      {open ? (
        <>
          <label><input type="checkbox" checked={on} onChange={(e) => setOn(e.currentTarget.checked)} /> {t("holdRuleOn")}</label>
          <label>{t("holdRuleBefore")} <input type="number" min="1" max="99" step="any" required disabled={!on} value={percent} onChange={(e) => setPercent(e.currentTarget.value)} /> {t("holdRuleAfter")}</label>
          {d.hold_adding?.length ? (
            <label><input type="checkbox" id="holdAdding" disabled={!on} checked={adding} onChange={(e) => setAdding(e.currentTarget.checked)} /> {t("holdRuleAdding", { tables: d.hold_adding.join(", ") })}</label>
          ) : null}
          <button type="submit" className="bt">{t("save")}</button>
          {said ? <span className="warnText" role="alert">{said}</span> : null}
        </>
      ) : (
        <>
          <span>{!rule.on ? t("holdRuleOff") : !d.hold_applies ? t("holdRuleNone") : t("holdRule", { percent: String(now) })}</span>
          {can("hold_setting", { job: d.job }) ? (
            <button type="button" className="link" id="holdRuleEdit" onClick={() => { setOn(rule.on); setAdding(rule.adding); setPercent(String(now)); setSaid(""); setOpen(true); }}>{t("holdRuleEdit")}</button>
          ) : null}
        </>
      )}
    </form>
  );
}
