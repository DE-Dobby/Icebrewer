// One run: where and why it stopped, the flow as it was then with its counts,
// each table, and what can be done about it. Only counts are kept, never rows.
import { t } from "../core/i18n.ts";
import { can, has, useMe } from "../core/can.ts";
import { returnFocus } from "../core/focus.ts";
import { numRows, phaseLabel, statusText, stoppedSaid } from "../core/outcome.ts";
import { state } from "../core/store.ts";
import { Details, MemorySummary } from "../editor/details.tsx";
import { num } from "../core/values.ts";
import { waitText } from "../ui/range.ts";
import { length, resumeRest, rowsText } from "../jobs/model.ts";
import { stepTitle } from "./collect-model.ts";
import { FlowDraw, type Node } from "../ui/FlowDraw.tsx";
import type { RunStatus } from "../api/types.ts";
import { bad, clockOf, dayKey, emptiedTable, gapSaid, monthDayOf, notReached, stepRows, type RecordStep } from "./model.ts";
import { follow } from "./Page.tsx";
import { CollectView, collects } from "./Collect.tsx";
import { HeldView, HoldRule, type HeldBack } from "./Held.tsx";
import * as page from "./state.ts";

export interface Detail {
  /** Somebody pressed Stop; the tables which it had loaded before. */
  stopped?: boolean;
  stopped_loaded?: string[];
  job: string;
  name: string;
  run_id: string;
  started: string;
  status: RunStatus;
  duration?: number | null;
  run_date?: string | null;
  memory?: unknown;
  registered: boolean;
  /** The file of a job which is not registered, where it is still there. */
  file?: string | null;
  /** Null where the job file of that time was not kept. */
  flow: { key: string; kind: string; name: string; inputs: string[]; table?: string }[] | null;
  changed: boolean;
  kept?: string | null;
  steps?: Record<string, RecordStep>;
  tables_total: number;
  tables_loaded: number;
  blocked_by?: { job: string; name: string; held?: boolean };
  needs_reconciliation?: string[];
  resume?: { available: boolean; reason?: string | null };
  retry?: { attempt: number; times: number; at: string; said?: string } | null;
  new_tables?: import("../steps/collect/NewTables.tsx").Asked[];
  /** A schedule started it at this time. */
  scheduled?: string;
  /** With sign-in: who started it. A name only for who may read the record. */
  by?: { schedule?: boolean; cli?: boolean; name?: string };
  attempts?: { started: string; status: string; error?: string | null; name?: string; held?: boolean; duration?: number | null }[];
  together?: { id: string; name: string; status: string }[];
  night_view?: Night | null;
  going: boolean;
  /** The entry of the line which can be stopped, while it runs. */
  stop?: { id: string; night: boolean };
  refused?: Record<string, string>;
  error?: string;
  /** What held the run back, the rows each held table has now, and whether
   * this data can still be loaded. */
  held?: HeldBack;
  held_now?: Record<string, number>;
  accept?: { available: boolean; reason?: string | null };
  accepted?: { at: string };
  hold_rule?: { on: boolean; below: number; adding: boolean };
  hold_adding?: string[];
  held_refused?: string;
  hold_applies?: boolean;
  /** The applied job, which a new run is asked for. */
  applied?: string;
}

interface LeftOut { job: string; name: string; why: "failed" | "held" | "waits" | "never"; on: string | null; after: boolean }

/** Why a job is left, and what to do about it, as the command line says it. */
function LeftOutList({ jobs, nothing }: { jobs: LeftOut[]; nothing: boolean }) {
  const why = { failed: "allLeftFailed", held: "allLeftHeld", waits: "allLeftWaits", never: "allLeftNever" } as const;
  return (
    <div id="leftOut" className="warnText" role="status">
      <p>{t("nightLeftOut")}</p>
      <ul>{jobs.map(j => <li key={j.job}>{t(why[j.why], { job: j.name, on: j.on ?? "" })}</li>)}</ul>
      {jobs.filter(j => j.why !== "waits").map(j => <p key={j.job}>{t(j.after ? "allLeftRunAfter" : "allLeftRun", { job: j.name })}</p>)}
      {nothing && <p>{t("nightNothingLeft")}</p>}
    </div>
  );
}

interface Night {
  run_id: string;
  started: string;
  /** The jobs a resume of the whole run would run. */
  left?: number;
  /** Those it does not run and which have not succeeded. */
  left_out?: LeftOut[];
  rerun_failed?: number;
  running: boolean;
  resumable: boolean;
  total: number;
  failed: number;
  not_run: number;
  jobs: { id: string; name: string; status: string; error?: string | null; because?: { name: string; held?: boolean }; retry?: { said: string; attempt: number; times: number; at: string }; later?: { run_id: string; started: string } }[];
}

const heldShort = (by: { name: string; held?: boolean }) =>
  t(by.held ? "heldWaitsShort" : "heldShort", { job: by.name });

export const statusWord = (status: string) =>
  ({
    success: t("success"), failed: t("failed"), partial: t("partialRun"), running: t("running"),
    interrupted: t("interrupted"), stopped: t("runStopped"), waiting: t("waiting"), not_run: t("not_run"), held: t("held"),
  })[status] ?? status;

export function Chip({ status, waits }: { status: string; waits?: boolean }) {
  const kind = status === "success" ? " g" : status === "running" || status === "waiting" ? " o" : status === "not_run" ? " dashed" : status === "held" ? " w" : bad(status) ? " r" : "";
  return <span className={"chip result" + kind}>{waits ? t("rtState") : statusWord(status)}</span>;
}

/** Why a run cannot go on where it stopped. */
function cannot(reason: string) {
  const reasons: Record<string, () => string> = {
    different_file: () => t("resumeDifferent"), newer_run: () => t("resumeNewer"), source_changed: () => t("resumeSource"),
    timezone_changed: () => t("resumeTimezone"), upstream_changed: () => t("resumeUpstream"), kept_data_missing: () => t("resumeMissing"),
    expired: () => t("resumeExpired"), not_kept: () => t("resumeSize"),
  };
  // The sentence about a changed source says itself that the run cannot be resumed.
  if (reason === "source_changed") return t("resumeSource");
  return t("cannotResume") + " " + (reasons[reason]?.() ?? "");
}

function failedStep(d: Detail) {
  return Object.entries(d.steps ?? {}).find(([, s]) => s.status === "failed" || s.error);
}

/** Every step which failed, named. */
const failedNames = (d: Detail) =>
  Object.entries(d.steps ?? {}).filter(([, s]) => s.status === "failed" || s.error).map(([key]) => stepName(d, key)).join(", ");

export const stepName = (d: Detail, key: string) =>
  stepTitle(d.flow ?? [], key, { code: t("apiCode"), check: t("checksTitle") }) ?? d.steps?.[key]?.title ?? d.steps?.[key]?.table ?? key;

/** The memory report with its largest step called as the drawing calls it. */
const named = (d: Detail, m: any) =>
  m.peak_step && d.flow?.some(s => s.key === m.peak_step) ? { ...m, peak_name: stepName(d, m.peak_step) } : m;

/** A step of a run which waits to be tried again, and has not been done. */
const waits = (d: Detail, step?: RecordStep) => !!d.retry && (!!step?.error || notReached(step));

function note(d: Detail, key: string, kind: string, inputs: string[]) {
  const step = d.steps?.[key];
  if (waits(d, step)) return { note: t("rtState"), off: true };
  if (step?.error) return { note: step.reason ?? step.error, bad: true };
  if (d.status === "not_run" || notReached(step)) return { note: t("not_run"), off: true };
  if (step!.outcome === "no_new_files") return { note: t("noNewFiles") };
  if (step!.outcome === "already_loaded" && step!.committed == null) return { note: t("already_loaded") };
  if (step!.status === "running") return { note: t("running") };
  if (kind === "load") {
    if (step!.committed == null) return { note: t("not_run"), off: true };
    return { note: rowsText(step!.committed) };
  }
  const rows = stepRows(step);
  if (rows == null) return { note: "" };
  const before = inputs.length === 1 ? stepRows(d.steps?.[inputs[0]]) : null;
  const less = before != null && rows < before ? " −" + num(before - rows) : "";
  return { note: rowsText(rows) + less };
}

/** " +2 columns": what a step added to the columns of its first input. */
function added(d: Detail, kind: string, key: string, inputs: string[]) {
  const now = d.steps?.[key]?.columns, before = d.steps?.[inputs[0]]?.columns;
  if (kind === "load" || kind === "union" || now == null || before == null || now <= before) return "";
  return " " + t(now - before === 1 ? "historyColumnAdded" : "historyColumnsAdded", { count: num(now - before) });
}

function Flow({ d }: { d: Detail }) {
  if (!d.flow)
    return d.status === "not_run" ? null : (
      <p className="notice" id="noFlow">{d.kept === "secret" ? t("historyNotKeptSecret") : t("historyNotKept")}</p>
    );
  const nodes: Node[] = d.flow.map(s => {
    const said = note(d, s.key, s.kind, s.inputs);
    return { ...s, ...said, name: stepName(d, s.key), note: said.note + (said.bad || said.off ? "" : added(d, s.kind, s.key, s.inputs)) };
  });
  return (
    <>
      {d.changed ? <p className="notice" id="changedSince">{t("historyChanged")}</p> : null}
      <div className="card flowCard">
        <FlowDraw nodes={nodes} label={t("historyFlow")} />
      </div>
    </>
  );
}

function Tables({ d }: { d: Detail }) {
  const found = Object.entries(d.steps ?? {}).filter(([k, s]) => s.table && (!d.flow || d.flow.some(f => f.key === k && f.kind === "load") || !d.flow.some(f => f.key === k)));
  if (!found.length) return null;
  const total = d.tables_total || found.length;
  return (
    <section>
      <h2>{t("loadedSummary", { loaded: num(d.status === "success" ? total : d.tables_loaded), total: num(total) })}</h2>
      <div className="targets">
        {found.map(([key, s]) => {
          const unsure = d.needs_reconciliation?.includes(s.table!);
          const loaded = !s.error && s.committed != null && s.outcome !== "unchanged";
          const same = !s.error && (s.outcome === "unchanged" || s.outcome === "no_new_files" || s.outcome === "already_loaded");
          const later = !loaded && !same && !!d.retry;
          const state = later ? t("rtState") : unsure ? t("historyUnsure") : loaded && emptiedTable(s) ? t("tableEmptied") : loaded ? t("historyLoaded") : same ? t("sameRows") : t("historyKeptRows");
          // Each count the record has, also a zero: "Updated 0" says something.
          const changes = ([["added", "inserted"], ["updated", "rowsUpdated"], ["deleted", "deleted"]] as const)
            .filter(([field]) => s[field] != null)
            .map(([field, word]) => t(word) + " " + numRows(s[field]!));
          const count = !loaded ? "" : [rowsText(s.committed!), ...changes].join(" · ");
          return (
            <div key={key} className={"card target " + (loaded || same ? "ok" : later ? "" : "no")} data-table={s.table}>
              <b><i aria-hidden="true">{loaded || same ? "✓" : later ? "…" : "×"}</i>{s.table}</b>
              <span><em>{state}</em><span>{count}</span></span>
            </div>
          );
        })}
      </div>
      {d.needs_reconciliation?.length ? <p className="notice warnText">{t("reconcileTables", { tables: d.needs_reconciliation.join(", ") })}</p> : null}
    </section>
  );
}

/** The one sentence which tells apart a run with nothing new, one which emptied
 * a table and one which changed no table because it did not go through. */
function Said({ d }: { d: Detail }) {
  const records = Object.values(d.steps ?? {});
  const emptied = records.filter((s) => s.table && !s.error && emptiedTable(s));
  if (emptied.length)
    return <>{emptied.map((s) => <p key={s.table} className="notice warnText" id="runSaid" data-ran="emptied">{t("runSaidEmptied", { table: s.table!, count: rowsText(Number(s.deleted)) })}</p>)}</>;
  const same = ["unchanged", "nothing_new", "no_new_files", "already_loaded"];
  const written = records.some((s) => s.committed != null && !same.includes(s.outcome ?? ""));
  if (d.status === "success" && !written && records.some((s) => same.includes(s.outcome ?? "")))
    return <p className="notice" id="runSaid" data-ran="nothing">{t("runSaidNothing")}</p>;
  if (d.status === "failed" && !d.retry && !d.tables_loaded && !written && !d.needs_reconciliation?.length && records.some((s) => s.table))
    return <p className="notice" id="runSaid" data-ran="kept">{t("runSaidKept")}</p>;
  return null;
}

/** Tables which lack rows since an answer left them out, with the way to build
 * them anew while this is the newest run. */
function Gaps({ d, editor }: { d: Detail; editor: string | null }) {
  const found = Object.values(d.steps ?? {}).filter((s) => s.table && s.gap);
  if (!found.length) return null;
  const lacking = found.some((s) => !s.gap!.rebuilt);
  return (
    <div className={lacking ? "notice warnText" : "notice"} id="gaps">
      {found.map((s) => <p key={s.table} data-gap={s.table}>{gapSaid(s.gap!, s.table!)}</p>)}
      {lacking && editor && can("run") && d.resume?.reason !== "newer_run" ? <a className="bt" href={editor + "&rebuild"}>{t("tablesFromStart")}</a> : null}
    </div>
  );
}

/** The editor's words about a record name steps as the job does. */
function nameSteps(d: Detail) {
  state.N = Object.fromEntries(
    Object.entries(d.steps ?? {}).map(([key, s]) => {
      const kind = d.flow?.find(f => f.key === key)?.kind ?? (s.table ? "load" : "");
      return [key, { t: kind, n: stepName(d, key), c: [] }];
    }),
  ) as unknown as typeof state.N;
}

/** The preview of the job in the editor, for the run date of this run. */
const previewHref = (d: Detail) => "/?job=" + encodeURIComponent(d.job) + "&preview=" + encodeURIComponent(d.run_date ?? "");

function Steps({ d }: { d: Detail }) {
  nameSteps(d);
  const rows = Object.entries(d.steps ?? {});
  if (!rows.length) return null;
  const unused = rows.map(([, s]) => s.account?.unused_date).find(Boolean);
  // The past run keeps no example values. Preview reads them again.
  const examples = d.registered && can("flow") ? <a className="bt" href={previewHref(d)}>{t("preview")}</a> : null;
  return (
    <>
      {/* Every step which loads keeps it: said once for the run. */}
      {unused ? <p className="notice warnText" id="unusedDate">⚠ {t("unusedDate", { date: unused })}</p> : null}
      {/* Under a run of all jobs, the steps of this one are a click away. */}
      <details className="card fold" id="stepsFold" open={!d.night_view && !collects(d) && !d.held}>
        <summary>{t("nightSteps")}</summary>
        <table id="steps">
          <thead>
            <tr><th>{t("step")}</th><th>{t("status")}</th><th className="num">{t("rowCount")}</th><th className="num">{t("duration")}</th></tr>
          </thead>
          <tbody>
            {rows.map(([key, s]) => (
              <tr key={key} data-step={key} className={s.status === "failed" && !d.retry ? "failedRow" : undefined}>
                <td>{stepName(d, key)}<Details r={s} step={key} examples={examples} /></td>
                <td>{waits(d, s) ? t("rtState") : (s.status === "skipped" && !d.tables_total ? statusText("skipped") : phaseLabel(s)) + " " + (s.error ?? "")}</td>
                <td className="num">{stepRows(s) == null ? "" : num(stepRows(s))}</td>
                <td className="num">{s.duration == null ? "" : length(s.duration)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {examples && d.run_date ? <p>{examples}</p> : null}
      </details>
    </>
  );
}

const stamp = (value: string) => monthDayOf(new Date(value)) + " " + clockOf(value);

function Attempts({ d }: { d: Detail }) {
  if (!d.attempts?.length) return null;
  const said = (status: string, error?: string | null, because?: { name: string; held?: boolean }) =>
    status === "not_run" && because ? t("not_run") + " · " + heldShort(because) : [statusWord(status), error].filter(Boolean).join(" · ");
  return (
    <section>
      <h2>{t("historyAttempts")}</h2>
      <div className="card">
        <table id="attempts">
          <thead><tr><th>{t("attemptTime")}</th><th>{t("attemptResult")}</th></tr></thead>
          <tbody>
            <tr>
              <td>{stamp(d.started)}</td>
              <td>{d.status === "success" ? t(d.accepted ? "holdLoaded" : "attemptAgain") : said(d.status, failedStep(d)?.[1].reason, d.blocked_by)}</td>
            </tr>
            {[...d.attempts].reverse().map((a, i) => (
              <tr key={i}><td>{stamp(a.started)}</td><td className={bad(a.status) ? "stopped" : ""}>{said(a.status, a.error, a.name ? { name: a.name, held: a.held } : undefined)}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The other jobs of the same run: a whole run of all jobs, or those linked to this one. */
function Together({ d }: { d: Detail }) {
  const { busy } = page.store.use();
  const night = d.night_view;
  if (!night) {
    if (!d.together?.length) return null;
    return (
      <section>
        <h2>{t("historyTogether")}</h2>
        <ul className="card together">
          {d.together.map(j => (
            <li key={j.id}><a {...follow({ job: j.id, run: d.run_id })}>{j.name}</a> <Chip status={j.status} /></li>
          ))}
        </ul>
      </section>
    );
  }
  // Offered where the jobs page offers it: where a resume has a job to run.
  const offered = night.resumable && night.left !== 0;
  const held = night.jobs.filter(j => j.status === "held").length;
  return (
    <section>
      <h2>{t("historyNight")}</h2>
      {night.failed + night.not_run + held ? (
        <p className="warnText" role="status">{t("nightSummary", { total: night.total, failed: night.failed, not_run: night.not_run })}{held ? t("nightHeld", { held }) : ""}</p>
      ) : night.jobs.every(j => j.status === "success") ? (
        <p role="status">{t("nightDone", { total: night.total })}</p>
      ) : null}
      <div className="card">
        <table id="night">
          <thead><tr><th>{t("job")}</th><th>{t("status")}</th></tr></thead>
          <tbody>
            {night.jobs.map(j => {
              const why = j.status === "not_run" ? j.because && heldShort(j.because)
                : j.retry ? [j.retry.said, waitText(j.retry)].join(" · ") : j.error;
              return (
                <tr key={j.id} data-job={j.id} data-status={j.status}>
                  <td>{j.id === d.job ? <b>{j.name}</b> : <a {...follow({ job: j.id, run: d.run_id })}>{j.name}</a>}</td>
                  <td className={bad(j.status) ? "stopped" : ""}>{j.retry ? t("rtState") : statusWord(j.status)}{why ? " · " + why : ""}{j.later && <> · <a {...follow({ job: j.id, run: j.later.run_id })}>{t("nightLater", { time: stamp(j.later.started) })}</a></>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {night.left_out?.length ? <LeftOutList jobs={night.left_out} nothing={night.left === 0} /> : null}
      {(offered || night.running) && can("resume_all") ? (
        <p className="resumeAll">
          <button type="button" className="bt p" id="resumeNight" disabled={busy || night.running} onClick={(e) => { returnFocus(e.currentTarget); void page.resume("resume_all", { run_id: night.run_id }); }}>
            {night.running ? t("running") : night.left ? resumeRest(night.left, night.rerun_failed ?? 0) : t("resumeJob")}
          </button>
          <span className="quiet">{t("nightResumeOnly")}</span>
        </p>
      ) : null}
    </section>
  );
}

/** "· name" or "· Schedule" after the time of the start. */
function starter(d: Detail) {
  return d.by?.schedule ? t("acBySchedule") : d.by?.cli ? t("acCommandLine") : (d.by?.name ?? "");
}

export function RunView({ d }: { d: Detail }) {
  const { busy, stopping } = page.store.use();
  useMe();
  const day = new Date(d.started);
  const failed = failedStep(d);
  const stopped = bad(d.status);
  const running = d.going || d.status === "running";
  const latest = d.resume?.reason !== "newer_run";
  // What goes on with a run is asked of the job, so only a registered one is
  // offered it here; the editor does it for a file.
  const editor = d.registered ? "/?job=" + encodeURIComponent(d.job) : d.file ? "/?file=" + encodeURIComponent(d.file) : null;
  const reason = d.status === "not_run" ? (d.blocked_by ? heldShort(d.blocked_by) : "") : (failed?.[1].reason ?? "");
  return (
    <>
      <div className="heading" id="runView" data-bar="page">
        <a className="bt" id="back" {...follow({ day: dayKey(day) })}>‹ {monthDayOf(day)}</a>
        <h1 id="pageTitle">{d.name}</h1>
        {d.status === "held" && !running ? null : <Chip status={running ? "running" : d.stopped ? "stopped" : d.status} waits={!!d.retry} />}
        <span className="quiet" id="meta">
          {[
            t("historyStarted", { time: clockOf(d.started) }),
            starter(d),
            d.status === "not_run" ? "" : length(d.duration),
            d.run_date ? t("rdName") + " " + d.run_date : "",
          ].filter(Boolean).join(" · ")}
        </span>
        <span className="sp" />
        {(d.stop || (d.retry && d.status !== "success")) && (d.stop ? can("line", { op: "stop" }) : can("retry_stop")) ? (
          <button type="button" className="bt" id="stopRun" disabled={stopping} onClick={() => page.stop(d)}>
            {d.stop?.night ? t("lineStopNight") : t("lineStop")}
          </button>
        ) : null}
        {editor ? <a className="bt" id="openJob" href={editor}>{t("openEditor")}</a> : null}
        {d.registered && (d.resume?.available || d.going) && can("resume_run") ? (
          <button type="button" className="bt p" id="resumeRun" disabled={busy || running} onClick={(e) => { returnFocus(e.currentTarget); void page.resume("resume_run", { job: d.job, run_id: d.run_id }); }}>
            {running ? t("running") : "▷ " + t(d.night_view ? "resumeThisOnly" : "resumeJob")}
          </button>
        ) : null}
      </div>
      {d.refused ? <p className="notice warnText" role="alert">{Object.values(d.refused).join(" ")}</p> : null}
      {d.retry ? <p className="notice" role="status">{d.retry.said} {waitText(d.retry)}</p> : null}
      {stopped && !(collects(d) && !d.stopped) ? (
        <div id="stoppedAt">
          <b>{d.stopped ? t("runStopped") : d.status === "not_run" ? t("not_run") : failed ? t("historyStoppedAt", { step: failedNames(d) }) : t("interruptedReason")}</b>
          <span>{d.stopped ? stoppedSaid(d) : reason}</span>
          <span className="sp" />
          {editor && latest && failed && !d.stopped && can("save") ? <a className="bt" id="repair" href={editor + "&fix"}>{t("historyRepair")}</a> : null}
          {editor && latest && failed && !d.stopped && has("ai.use") ? <a className="bt" id="askWhy" href={editor + "&ai=why"}>{t("talkAskWhy")}</a> : null}
          {d.status === "not_run" && d.blocked_by ? <a className="bt" {...follow({ job: d.blocked_by.job, run: d.run_id })}>{t("historyWhyHeld")}</a> : null}
        </div>
      ) : null}
      {stopped && !d.going && d.resume && !d.resume.available && d.status !== "not_run" && d.resume.reason ? (
        <p className="notice quiet" id="cannotResume">{cannot(d.resume.reason)}</p>
      ) : null}
      {d.registered ? null : <p className="notice quiet">{t("historyGone")}</p>}
      <Said d={d} />
      <Gaps d={d} editor={editor} />
      {d.accepted && d.status === "success" ? <p className="notice" id="accepted">{t("holdAccepted")}</p> : null}
      {d.status === "held" && d.held ? <HeldView d={d} editor={editor} />
        : collects(d) ? <CollectView d={d} editor={editor} /> : <><Flow d={d} /><Tables d={d} /></>}
      <Together d={d} />
      <Attempts d={d} />
      <Steps d={d} />
      {d.memory ? <p className="quiet" id="memory"><MemorySummary m={named(d, d.memory)} /></p> : null}
      <HoldRule key={d.job} d={d} />
    </>
  );
}
