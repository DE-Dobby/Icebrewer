// How far a collect step has read, as the tables of the job hold it.
import { useEffect, useState } from "react";
import { has } from "../../core/can";
import { fill, t } from "../../core/i18n";
import { onStale } from "../../core/server";
import { redraw, serialize, state } from "../../core/store";
import { num } from "../../core/values";
import { startRun } from "../../core/run";
import { python } from "../python/state";
import { shortValue } from "./logic";
import { Question, type Asked } from "./NewTables";
import { gapText, type Gap } from "./gap";

export type Held = {
  state: "not_run" | "kept" | "no_position" | "disagree" | "source_changed" | "other";
  value?: unknown;
  label?: string | null;
  more?: boolean;
  written?: string | null;
  tables?: { table: string; rows?: number | null }[];
  error?: string;
  asked?: Asked[];
  gaps?: (Gap & { table: string; rows: number | null })[];
  /** Whether the code as saved takes a position, null where it cannot be told. */
  takes?: boolean | null;
};

type Answer = {
  error?: string;
  new_tables?: Asked[];
  gaps?: (Gap & { table: string; rows: number | null; steps: string[] })[];
  steps?: {
    step: string;
    takes_position?: boolean | null;
    state: Held["state"];
    tables: { table: string; position?: unknown; label?: string | null; more?: boolean; written?: string | null; rows?: number | null; state: string }[];
  }[];
};

/** One step's answer: its tables hold the same place where they agree. */
function heldOf(data: Answer, step: string): Held {
  const found = data.steps?.find((x) => x.step === step);
  // Steps which fill one table are asked about together.
  const asked = data.new_tables?.filter((x) => x.step.split(", ").includes(step));
  const gaps = data.gaps?.filter((x) => x.steps.includes(step));
  if (!found) return { state: "not_run", error: data.error, asked, gaps };
  const kept = found.tables.find((x) => x.state === "kept");
  return {
    asked,
    gaps,
    state: found.state,
    takes: found.takes_position,
    value: kept?.position,
    label: kept?.label,
    more: found.tables.some((x) => x.more),
    written: kept?.written,
    tables: found.tables,
  };
}

const held = new Map<string, { data?: Held; old?: boolean; loading?: boolean }>();
onStale(() => {
  for (const item of held.values()) item.old = true;
  redraw();
});

/** What is known of the step's position; asked again after tables may have changed. */
export function positionOf(step: string): Held | undefined {
  const steps = serialize();
  const key = JSON.stringify([state.job, step, Object.entries(steps).filter(([, s]) => s.type === "collect" || s.type === "load")
    .map(([k, s]) => [k, s.code, s.connections, s.table, s.mode, s.inputs])]);
  let item = held.get(key);
  if (!item) held.set(key, (item = {}));
  else if (!item.old) return item.data;
  if (item.loading) return item.data;
  const asked = item;
  asked.loading = true;
  asked.old = false;
  python<Answer>({ op: "positions", doc: { steps, run_date: state.runDate } }).then((data) => {
    asked.loading = false;
    asked.data = heldOf(data, step);
    redraw();
  });
  return item.data;
}

const stateWords = {
  not_run: "posNotRun", kept: "posKept", no_position: "posNone", disagree: "posDisagree",
  source_changed: "posSourceChanged", other: "posOther",
} as const;

export const when = (value: string) =>
  new Date(value).toLocaleString(document.documentElement.lang, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** The label large, the value behind a button which is shut. */
export function Value({ label, value }: { label?: string | null; value?: unknown }) {
  return (
    <>
      <p className="colBig">{label ? t("posReadTo", { label }) : value === undefined || value === null ? t("posNone") : <code>{shortValue(value)}</code>}</p>
      {value !== undefined && value !== null && (
        <details className="colMore">
          <summary>{t("posValue")}</summary>
          <pre tabIndex={0}>{JSON.stringify(value)}</pre>
        </details>
      )}
    </>
  );
}

export function PositionCard({ step, appends, takes }: { step: string; appends: boolean; takes?: boolean }) {
  const data = positionOf(step);
  const [asking, setAsking] = useState(false);
  const [same, setSame] = useState(false);
  const [anew, setAnew] = useState(false);
  useEffect(() => { setAsking(false); setSame(false); setAnew(false); }, [step]);
  const busy = state.busy || !!state.liveRun;
  // Each of the buttons starts a run of the job as it stands on the page.
  const runs = has("jobs.run");
  // Code which takes no position is told of nothing: every run reads it all.
  const every = (takes ?? data?.takes) === false || data?.state === "no_position";
  const shown = data?.state === "kept" && data.more ? "posMore" : data && stateWords[every ? "no_position" : data.state];
  const kept = !!data && data.value !== undefined && data.value !== null;
  const rows = data?.tables?.reduce((sum, x) => sum + (x.rows ?? 0), 0) ?? 0;
  return (
    <div className="colCard" data-state={data?.state}>
      <p className="colHead">
        <b>{t("posTitle")}</b>
        {shown && <span className="colState" data-state={data?.more ? "more" : data?.state}>{t(shown)}</span>}
      </p>
      {runs && !!data?.asked?.length && (
        <div className="colAsk colTables" role="group" aria-label={t("tablesTitle")}>
          <Question found={data.asked} busy={busy} pick={(given, button) => {
            void startRun(false, button, undefined, false, false, false, false, given);
          }} />
          <p className="mu">{t("tablesRuns")}</p>
        </div>
      )}
      {!!data?.gaps?.length && !data.asked?.length && (
        <div className="colAsk colGaps" role="group" aria-label={t("tablesFromStart")}>
          {data.gaps.map((x) => <p key={x.table} className="warnText" data-gap={x.table}>{gapText(x, x.table)}</p>)}
          {!runs ? null : !anew ? (
            <button type="button" className="bt" data-f="colStep:anew" disabled={busy} onClick={() => setAnew(true)}>{t("tablesFromStart")}</button>
          ) : (
            <>
              <p>{t("tablesFromStartSays")}</p>
              {data.gaps.map((x) => <p key={x.table}>{x.rows === null ? fill(t("tablesReplacesUncounted"), { table: x.table }) : fill(t("tablesReplaces"), { table: x.table, rows: num(x.rows) })}</p>)}
              <button type="button" className="bt" data-f="colStep:anewNo" autoFocus onClick={() => setAnew(false)}>{t("connCancel")}</button>
              <button type="button" className="bt p" data-f="colStep:anewYes" disabled={busy} onClick={(e) => {
                setAnew(false);
                void startRun(false, e.currentTarget, undefined, false, false, false, false, { new_tables: "from-start" });
              }}>{t("tablesFromStart")}</button>
            </>
          )}
        </div>
      )}
      {every && !data?.error ? <p className="mu">{t("posEvery")}</p>
        : !data ? <p className="mu">{t("fieldReading")}</p>
        : data.error ? <p className="sqlFail">{data.error}</p>
        : data.state === "not_run" ? <p className="mu">{t("posFirst")}</p>
        : (
          <>
            {(kept || data.label) && <Value label={data.label} value={data.value} />}
            {data.written && <p className="mu colNote">{t("posWritten", { time: when(data.written) })}</p>}
            {runs && data.state === "source_changed" && !asking && (
              <button type="button" className="bt" data-f="colStep:same" disabled={busy} onClick={() => setSame(true)}>{t("posSame")}</button>
            )}
            {same && data.state === "source_changed" && (
              <div className="colAsk" role="group" aria-label={t("posSame")}>
                <p>{t("posSameWarn")}</p>
                <button type="button" className="bt" data-f="colStep:sameNo" autoFocus onClick={() => setSame(false)}>{t("connCancel")}</button>
                <button type="button" className="bt p" data-f="colStep:sameYes" disabled={busy} onClick={(e) => {
                  setSame(false);
                  void startRun(false, e.currentTarget, undefined, false, false, false, true);
                }}>{t("posSame")}</button>
              </div>
            )}
            {runs && !appends && kept && !asking && (
              <button type="button" className="bt" data-f="colStep:again" disabled={busy} onClick={() => setAsking(true)}>{t("posAgain")}</button>
            )}
            {asking && (
              <div className="colAsk" role="group" aria-label={t("posAgain")}>
                <p>{rows ? t("posAgainRows", { rows: num(rows) }) : t("posAgainSure")}</p>
                <button type="button" className="bt" data-f="colStep:againNo" autoFocus onClick={() => setAsking(false)}>{t("connCancel")}</button>
                <button type="button" className="bt p" data-f="colStep:againYes" disabled={busy} onClick={(e) => {
                  setAsking(false);
                  void startRun(false, e.currentTarget, undefined, false, false, true);
                }}>{t("posAgain")}</button>
              </div>
            )}
          </>
        )}
    </div>
  );
}
