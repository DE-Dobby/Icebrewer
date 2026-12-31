// The schedule of a job: the panel beside the graph in the editor, and beside
// the table on the schedule tab of the list of jobs.
import { useCallback, useEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { took } from "../core/took";
import { can, has, permissionName, useMe } from "../core/can";
import { call, Failed, type Halt, type Job, type Timing, mayChange } from "./api";
import { Box } from "./Dialogs";
import { timingOfFill } from "../ai/talk";
import { dated, dayName, haltWhy, haltWord, isWeekdays, moment, timingOf, timingWords, until, weekly, WEEK, type Kind } from "./timing";

export type PanelProps = {
  /** Null where the job has no name yet. */
  job: string | null;
  close: () => void;
  /** The button of the bar says the saved timing. */
  saved: (words: string, halt?: Halt | null) => void;
  /** Change the job so that it can be scheduled. */
  cure: (kind: string, table: string, job?: string) => void;
  /** ``job`` is the entry which runs all jobs. */
  all?: boolean;
  /** The timing was saved or removed, where the form then goes away. */
  done?: () => void;
  /** Whether something was changed which is not saved. */
  unsaved?: (dirty: boolean) => void;
  /** Where the list has no graph beside the form: whose form it is. */
  heading?: { off?: boolean; title: string; tables: string[]; href: string | null; act?: React.ReactNode };
  /** Changes when the list sees the entry paused or resumed. */
  stamp?: string;
  /** Registers a file which was never run, so that it can have a time. */
  register?: () => Promise<unknown>;
  /** A timing to put in the form, as "every day 09:00"; nothing is saved. */
  fill?: string;
};

type Form = { kind: Kind; every: string; unit: "m" | "h"; time: string; days: number[]; cron: string; zone: string };

const here = () => Intl.DateTimeFormat().resolvedOptions().timeZone;
const zones = () => (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
const WORKDAYS = [1, 2, 3, 4, 5];

/** The form as the file holds it: Monday to Friday is "weekdays", seven days
 * are "daily", any other days a cron line. */
function timing(f: Form): Timing {
  if (f.kind === "every") return { every: f.every + f.unit };
  if (f.kind === "daily") return { daily: f.time };
  if (f.kind === "cron") return { cron: f.cron };
  const days = [...f.days].sort((a, b) => a - b);
  if (isWeekdays(days)) return { weekdays: f.time };
  if (days.length === 7) return { daily: f.time };
  const [hour = "0", minute = "0"] = f.time.split(":");
  return { cron: `${+minute} ${+hour} * * ${days.join()}` };
}

function formOf(job: Job): Form {
  const form: Form = { kind: "daily", every: "5", unit: "m", time: "03:00", days: WORKDAYS, cron: "0 3 * * *", zone: job.timezone || here() };
  if (!job.entry) return form;
  const [kind, value] = Object.entries(job.entry)[0] as [Kind, string];
  const week = kind === "cron" ? weekly(value) : null;
  form.kind = kind;
  if (kind === "every") Object.assign(form, { every: value.slice(0, -1), unit: value.slice(-1) });
  else if (week) Object.assign(form, week, { kind: "weekdays" });
  else if (kind === "cron") form.cron = value;
  else form.time = value;
  return form;
}

const cureWords: Record<string, "schedCureUpsert" | "schedCureOnlyNew" | "schedCureChangedRows" | "schedCureDate"> = {
  upsert: "schedCureUpsert", only_new: "schedCureOnlyNew", changed_rows: "schedCureChangedRows", replace_date: "schedCureDate",
};

export function Panel({ job, close, saved, cure, all, done, unsaved, heading, stamp, register, fill }: PanelProps) {
  const [data, setData] = useState<Job | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const asked = useRef(0);
  // What the form was filled from: a save against another file says so, and the
  // timezone goes along only where the person changed it.
  const base = useRef<{ revision: string; zone: string; entry: string; filed: boolean }>({ revision: "", zone: "", entry: "", filed: false });
  /** The file as it stands now, where it changed under the form. */
  const [moved, setMoved] = useState<Job | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  useMe();
  const request = { job, all };

  const load = useCallback(async (next: Form | null) => {
    if (!job) return;
    const number = ++asked.current;
    try {
      // No day chosen is no timing to look ahead with.
      const draft = next && !(next.kind === "weekdays" && !next.days.length);
      const found = await call<Job>("job", { job, all, ...(draft && { timing: timing(next), timezone: next.zone }) });
      if (number !== asked.current) return;
      setData(found);
      setError("");
      if (!next) {
        const form = found.broken ? null : filled(found);
        const asked = form && timingOfFill(fill);
        setForm(asked ? { ...form, ...asked } as Form : form);
        if (asked) void load({ ...form, ...asked } as Form);
      }
    } catch (e) {
      if (number === asked.current) setError((e as Error).message);
    }
  }, [job, all]);
  const filled = (found: Job) => {
    const form = formOf(found);
    base.current = { revision: found.revision, zone: form.zone, entry: JSON.stringify(timing(form)), filed: !!found.timezone };
    setMoved(null);
    return form;
  };
  useEffect(() => {
    title.current?.focus({ preventScroll: true });
    void load(null);
  }, [load]);
  // Paused or resumed on the list: what the form says of it is read again.
  const seen = useRef(stamp);
  useEffect(() => {
    if (seen.current === stamp) return;
    seen.current = stamp;
    if (form) void load(form);
  }, [stamp]);
  // A file which could not be read is asked for until it can.
  useEffect(() => {
    if (!data?.broken) return;
    const again = setTimeout(() => void load(null), 3000);
    return () => clearTimeout(again);
  }, [data, load]);

  const change = (part: Partial<Form>) => {
    const next = { ...form!, ...part };
    setForm(next);
    void load(next);
  };
  const zoned = !!form && form.kind !== "every" && form.zone !== base.current.zone;
  const dirty = !!form && (JSON.stringify(timing(form)) !== base.current.entry || zoned);
  useEffect(() => unsaved?.(dirty), [dirty]);
  const none = form?.kind === "weekdays" && !form.days.length;
  const write = async (changes: Record<string, unknown>, revision = base.current.revision) => {
    setBusy(true);
    try {
      // A file without a timezone takes the one shown, as a daily time needs one.
      const zone = zoned || (!base.current.filed && (form!.kind !== "every" || "maintain" in changes)) ? form!.zone : undefined;
      // A job may be called "all" or "maintain": its entry is named in full.
      if (!all && job! in changes) changes = { ["job." + job]: changes[job!] };
      const answer = await call<{ saved?: boolean; problems?: { text: string }[] }>("save", { revision, changes, timezone: zone });
      if (answer.saved === false) {
        setError(answer.problems?.map((x) => x.text).join("\n") ?? "");
        return setBusy(false);
      }
      if (done && !("maintain" in changes)) return done();
      const found = await call<Job>("job", request);
      setForm(filled(found));
      setData(found);
      setError("");
      saved(found.entry ? timingOf(found.entry) : "", found.halt);
    } catch (e) {
      // Nothing was written: show what the file holds now, and ask.
      if (e instanceof Failed && e.conflict) setMoved(await call<Job>("job", request).catch(() => null));
      else setError((e as Error).message);
    }
    setBusy(false);
  };
  const reload = () => {
    setData(moved);
    setForm(filled(moved!));
  };

  const resume = async () => {
    setBusy(true);
    try {
      await call("resume", { job: data!.halt!.resume });
      const found = await call<Job>("job", request);
      setData(found);
      setError("");
      saved(found.entry ? timingOf(found.entry) : "", found.halt);
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };
  const airflow = data?.runs_on === "airflow";
  // A pause or a switch of this computer says nothing about a run of Airflow.
  const halt = data?.entry && !airflow ? data.halt : null;
  const [removing, setRemoving] = useState(false);

  const refused = data?.refused ?? [];
  const same = !!data?.entry && !dirty;
  // Who may not change it reads the timing which is saved.
  const edits = mayChange();
  const field = (label: string, input: React.ReactNode) => <label className="scField"><b>{label}</b>{input}</label>;
  const shown = data && form && (data.registered || data.entry);
  const open = heading?.href && <a className="bt" data-f="sched:open" href={heading.href}>{t("schedOpenJob")}</a>;
  return (
    <>
    <div className="scPanel" onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } }}>
      <div className="scTop">
        <h2 ref={title} tabIndex={-1}>{heading?.title ?? t("schedTitle")}</h2>
        <button type="button" className="scLink mute" data-f="sched:close" onClick={close}>{t("close")}</button>
      </div>
      {!!heading?.tables.length && <p className="scOf">{heading.tables.join(", ")}</p>}
      {heading?.act}
      {!job && <p className="mu">{t("schedSaveFirst")}</p>}
      {data && !data.registered && <p className="mu">{t("schedRunFirst")}</p>}
      {data && !data.registered && register && (
        <p><button type="button" className="bt" data-f="sched:register" disabled={busy}
          onClick={() => { setBusy(true); void register().then(() => load(null)).finally(() => setBusy(false)); }}>{t("registerOnly")}</button></p>
      )}
      {data?.broken && <p className="scBox bad" role="alert">{data.broken}</p>}
      {job && !form && !error && !data?.broken && <p className="mu">{t("fieldReading")}</p>}
      {error && <p className="scFail" role="alert">{error}</p>}
      {shown && (
        <>
          {!edits && <p className="scSub"><b>{data.entry ? timingOf(data.entry) : t("schedNoEntry")}</b></p>}
          {!edits && <p className="scNote">{t("needsPermission", { permission: permissionName(has("jobs.edit") ? "jobs.run" : "jobs.edit") })}</p>}
          {edits && (
            <>
              <b className="scSub" id="scWhen">{t("schedWhen")}</b>
              <div className="scTabs" role="group" aria-labelledby="scWhen">
                {(["every", "daily", "weekdays", "cron"] as const).map((kind) => (
                  <button key={kind} type="button" data-f={"sched:" + kind} aria-pressed={form.kind === kind} onClick={() => change({ kind })}>
                    {kind === "cron" ? "cron" : t(kind === "every" ? "schedEvery" : kind === "daily" ? "schedDaily" : "schedDays")}
                  </button>
                ))}
              </div>
              {form.kind === "weekdays" && (
                <>
                  <div className="scDays" role="group" aria-label={t("schedDays")}>
                    {WEEK.map((day) => {
                      const on = form.days.includes(day);
                      return (
                        <button key={day} type="button" data-f={"sched:day:" + day} aria-pressed={on} aria-label={dayName(day, "long")}
                          onClick={() => change({ days: on ? form.days.filter((d) => d !== day) : [...form.days, day] })}>{dayName(day)}</button>
                      );
                    })}
                  </div>
                  <div className="scShort">
                    <button type="button" className="bt" data-f="sched:workdays" onClick={() => change({ days: WORKDAYS })}>{t("schedWeekdays")}</button>
                    <button type="button" className="bt" data-f="sched:weekend" onClick={() => change({ days: [6, 0] })}>{t("schedWeekend")}</button>
                  </div>
                </>
              )}
              <div className="scFields">
                {form.kind === "every" && (
                  <>
                    {field(t("schedEvery"), <input type="number" min={1} value={form.every} onChange={(e) => change({ every: e.target.value })} />)}
                    {field(t("schedUnit"), (
                      <select value={form.unit} onChange={(e) => change({ unit: e.target.value as "m" | "h" })}>
                        <option value="m">{t("schedUnitMinutes")}</option>
                        <option value="h">{t("schedUnitHours")}</option>
                      </select>
                    ))}
                  </>
                )}
                {(form.kind === "daily" || form.kind === "weekdays") && field(t("schedTime"), <input type="time" value={form.time} onChange={(e) => change({ time: e.target.value })} />)}
                {form.kind === "cron" && field("cron", <input type="text" spellCheck={false} value={form.cron} onChange={(e) => change({ cron: e.target.value })} />)}
                {form.kind !== "every" && field(t("schedZone"), (
                  <select value={form.zone} onChange={(e) => change({ zone: e.target.value })}>
                    {[...new Set([form.zone, "UTC", ...zones()])].map((z) => <option key={z}>{z}</option>)}
                  </select>
                ))}
              </div>
              {form.kind === "every" && <p className="scNote">{t("schedEveryRange")}</p>}
              {none && <p className="scFail" role="status">{t("schedPickDay")}</p>}
              {zoned && <p className="scNote" role="status">{t("schedZoneAll")}</p>}
              {data.problem && !none && <p className="scFail" role="status">{data.problem}</p>}
              {!!refused.length && (
                <>
                  <div className="scBox bad" role="status">
                    <b>{t("schedLeftOut")}</b>
                    {refused.map((r) => <p key={r.job! + r.code + r.table}>{all ? (r.name ?? r.job) + " · " : ""}{r.code === "scheduleAppend" ? t("schedAppends", { table: r.table! }) : r.text}</p>)}
                  </div>
                  {refused.some((r) => r.cures) && <b className="scSub">{t("schedPickCure")}</b>}
                  {refused.flatMap((r) => (r.cures ?? []).map((kind) => (
                    <button key={r.job! + r.table + kind} type="button" className="bt scCure" data-f={"sched:cure:" + kind} onClick={() => cure(kind, r.table!, r.job)}>
                      {all ? (r.name ?? r.job) + " · " : ""}{t(cureWords[kind])}
                    </button>
                  )))}
                </>
              )}
            </>
          )}
          {halt && (
            <div className="scBox warn moved" role="status">
              <p><b>{haltWord(halt)}</b></p>
              {haltWhy(halt) && <p>{haltWhy(halt)}</p>}
              {halt.kind === "paused" && edits && <p>{t("schedKeepsPause")}</p>}
              {halt.resume && can("schedule_resume") && <p><button type="button" className="bt" data-f="sched:resume" disabled={busy} onClick={() => void resume()}>{t("schedResume")}</button></p>}
            </div>
          )}
          {(all || !refused.length) && !none && !!data.next_times.length && (
            <>
              {!airflow && (halt || heading?.off) && <p className="scNote" role="status">{t("schedNotUntilOn")}</p>}
                  <p className="scSub"><b>{t("schedNext")}</b> <span className="mu">{data.timezone}</span></p>
                  <ul className="scTimes">
                    {data.next_times.map((at) => <li key={at}><b>{dated(at, data.timezone)}</b><span className="mu">{until(at)}</span></li>)}
                  </ul>
              {airflow ? (
                <div className="scBox scAirflow" role="note"><b>{t("placeRunsAirflow")}</b><p>{t("placeInAirflow")}</p></div>
              ) : !heading && (
                <p className="scBox scSwitch" data-on={data.switched}>
                  <i aria-hidden="true" />{t("schedThisComputer")} <b>{t(data.switched ? "schedOn" : "schedOff")}</b>
                  <span className="sp" />
                  {!data.switched && can("schedule_on") && <a href="/jobs?tab=schedule">{t("schedTurnOnThere")}</a>}
                </p>
              )}
              {data.care_timing && !heading && <p className="scNote">{t("schedCare")} · {timingWords(data.care_timing)}</p>}
              {data.often && !data.care && can("schedule_save", { changes: { maintain: null } }) && (
                <div className="scBox warn">
                  <p>{t("schedNoCare")}</p>
                  <button type="button" className="scLink" data-f="sched:care" disabled={busy} onClick={() => void write({ maintain: { daily: "04:00" } })}>{t("schedAddCare")}</button>
                </div>
              )}
            </>
          )}
          {!!data.runs?.length && (
            <>
              <b className="scSub">{t("schedLast")}</b>
              <ul className="scTimes scRuns">
                {data.runs.map((run) => {
                  const ok = run.status === "success";
                  const said = t(ok ? "success" : run.status === "stopped" ? "runStopped" : run.status === "running" ? "running" : "failed");
                  return (
                    <li key={run.started}>
                      <b>{moment(run.started, data.timezone)}</b>
                      <span className={ok ? "good" : "bad"} title={run.error ?? undefined}>{said + (run.error ? " · " + run.error : ok ? " · " + took(run.duration, run.duration < 10 ? 2 : 0) : "")}</span>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {moved && edits && (
            <div className="scBox warn moved" role="alert">
              <p><b>{t("schedMoved")}</b></p>
              <p>{t("schedMovedHolds", { timing: moved.entry ? timingOf(moved.entry) : t("schedNoEntry"), zone: moved.timezone ?? "-" })}</p>
              <p>
                <button type="button" className="bt" data-f="sched:useFile" onClick={reload}>{t("schedUseFile")}</button>{" "}
                <button type="button" className="bt" data-f="sched:useMine" disabled={busy || none} onClick={() => void write({ [job!]: timing(form) }, moved.revision)}>{t("schedUseMine")}</button>
              </p>
            </div>
          )}
        </>
      )}
      {(shown && edits) || open ? (
        <div className="scActions">
          {shown && edits && data.entry && <button type="button" className="scLink mute" data-f="sched:remove" disabled={busy} onClick={() => setRemoving(true)}>{t("schedRemove")}</button>}
          {heading && <span className="sp" />}
          {open}
          {shown && edits && <button type="button" className={refused.length ? "bt" : "bt p"} data-f="sched:save" disabled={busy || same || none || !!data.problem} onClick={() => void write({ [job!]: timing(form) })}>{t(heading ? "schedSaveShort" : "schedSave")}</button>}
        </div>
      ) : null}
      {shown && edits && <p className="scNote">{t("schedSavedIn")}</p>}
    </div>
    {removing && (
      <Box title={t("schedRemove")} close={() => setRemoving(false)}>
        <p>{t("schedRemoveAsk", { job: all ? t("schedAllJobs") : heading?.title ?? job! })}</p>
        <div className="scActions end">
          <button type="button" className="bt" autoFocus data-f="sched:removeNo" onClick={() => setRemoving(false)}>{t("connCancel")}</button>
          <button type="button" className="bt p" data-f="sched:removeYes" onClick={() => { setRemoving(false); void write({ [job!]: null }); }}>{t("schedRemove")}</button>
        </div>
      </Box>
    )}
    </>
  );
}
