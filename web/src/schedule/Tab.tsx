// The schedule of this computer: the second tab of the list of jobs.
import { took } from "../core/took";
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { can, useMe } from "../core/can";
import { call, Failed, type Entry, type Halt, type List } from "./api";
import { Airflow, TurnOn } from "./Dialogs";
import { Head, Menu } from "./Head";
import { useFrame } from "./Place";
import { CareCard, focusOf, JobName, RowButton, Side, Switch, Unsaved, type Edited } from "./Edit";
import type { Model } from "../jobs/model";
import { dated, days, haltWhy, haltWord, lasted, moment, parts, timingWords, until, words } from "./timing";

/** A job, a file or a draft as the list of jobs knows it. */
type JobRow = { id: string; kind: Model["kind"]; name: string; badge: string; label: string; tables: string[]; href: string | null };
/** What the list of jobs does for a job. */
export type Actions = { run: (job: string) => void; runAll: () => void; stop: (job: string) => void; register: (job: string) => Promise<unknown> };

/** A stop which the schedule made itself, or for something a person must do. */
const bad = (halt: Halt) => halt.kind === "silent" || halt.kind === "broken" || (halt.kind === "paused" && halt.code !== "schedulePausedByYou");

/** The entries which run a job: its own, and those which run it with others
 * (that of a job which it follows, and that of all jobs). ``twice`` where its
 * own time and one of those both run it. */
function timesOf(list: List | null, job: string) {
  const own = list?.entries.find((e) => e.key === "job." + job);
  const via = list?.entries.filter((e) => e !== own && e.key !== "maintain" && e.jobs.includes(job)) ?? [];
  const runs = (e: Entry) => e.state !== "paused" && e.state !== "left_out" && !e.not_running?.includes(job);
  return { own, via, twice: !!own && runs(own) && via.some(runs) };
}

/** What stands under a job's own time where something else runs it, too. */
function Also({ list, job, after }: { list: List | null; job: string; after: string[] }) {
  const { own, via, twice } = timesOf(list, job);
  if (!own || (!after.length && !via.length)) return null;
  const said = after.length ? t("schedAlsoAfter", { job: after.join(", ") }) : t("schedAlsoAll");
  return <small className={twice ? "bad" : undefined}>{said + (twice ? " · " + t("schedTwice") : "")}</small>;
}

/** The cell of the list of jobs: the timing, and what keeps it from running. */
export function Cell({ list, job, after = [] }: { list: List | null; job: string; after?: string[] }) {
  const { own, via } = timesOf(list, job);
  const entry = own ?? via[0];
  // A job which follows another has a way to run, with or without a time.
  if (!entry) return after.length ? <><b>{t("schedAfterJob", { job: after.join(", ") })}</b></> : <>–</>;
  const halt = entry.halt;
  const note = halt ? <small className={bad(halt) ? "bad" : undefined} title={haltWhy(halt)}>{haltWord(halt)}</small>
    : entry.state === "left_out" ? <small className="bad" title={entry.left_out[0]?.text}>{t("schedIsLeftOut")}</small>
    : entry.state === "running" && entry.running_since ? <small className="busy">{t("schedRunningSince", { time: moment(entry.running_since, list!.timezone).split(" ").at(-1)! })}</small>
    : null;
  return <><b>{!own && after.length ? t("schedAfterJob", { job: after.join(", ") }) : timingWords(entry.timing)}</b>{note}<Also list={list} job={job} after={after} /></>;
}

/** The entry names a job which is not here: there is nothing to run or pause. */
const gone = (entry: Entry) => entry.left_out.some((x) => x.code === "scheduleUnknown");

/** A long name of a table may take a second line after a mark in it. */
const marked = (name: string) => name.split(/(?<=[._])/).flatMap((part, i) => (i ? [<wbr key={i} />, part] : [part]));

const statusKey = (status?: string) =>
  status === "success" ? "success" : status === "stopped" ? "runStopped" : status === "running" ? "running" : status === "held" ? "held" : "failed";

function Next({ list, entry }: { list: List; entry: Entry }) {
  const two = (main: React.ReactNode, under?: React.ReactNode, cls = "") => <><b className={cls}>{main}</b>{under && <small>{under}</small>}</>;
  const halt = entry.halt;
  if (gone(entry)) return two(t("schedIsLeftOut"), t("schedGone"), "bad");
  if (halt?.kind === "paused") {
    const failures = halt.code !== "schedulePausedByYou" && (entry.failures ?? 0) > 1;
    return two(haltWord(halt), <span title={halt.text}>{failures ? t("schedFailedTimes", { count: entry.failures! }) : haltWhy(halt)}</span>, bad(halt) ? "bad" : "");
  }
  if (entry.state === "left_out") return two(t("schedIsLeftOut"), entry.left_out[0]?.text, "bad");
  if (halt) return two(haltWord(halt), haltWhy(halt), bad(halt) ? "bad" : "");
  if (entry.state === "running") return two(t("schedAfterThis"), t("schedOnceOnly"));
  return two(dated(entry.next, list.timezone), until(entry.next));
}

function Last({ list, entry, name }: { list: List; entry: Entry; name: (job: string) => string }) {
  const zone = list.timezone, missed = list.missed.filter((m) => entry.jobs.includes(m.job));
  const last = entry.last;
  let body: React.ReactNode = "–";
  if (list.on && entry.state === "running" && entry.running_since) {
    const { round = 1, label } = entry.at_round ?? {};
    body = (
      <>
        <b>{round > 1 ? t("schedCatching", { round }) : t("schedRunningSince", { time: moment(entry.running_since, zone).split(" ").at(-1)! })}</b>
        <small>{label ? t("schedReadTo", { label }) : t("schedSoFar", { time: lasted(entry.running_since) })}</small>
      </>
    );
  } else if ((list.on || last?.by) && last) {
    const failed = last.status !== "success" && last.status !== "running";
    const why = last.failed?.[0]?.error ?? last.error;
    body = (
      <>
        <b>{moment(last.started ?? last.at, zone)} {last.by === "airflow" ? t("placeByAirflow") + " · " : ""}{last.resumed ? t("schedResumedRun") + " · " : ""}{t(statusKey(last.status))}</b>
        {failed && why ? <small className="bad" title={why}>{why}</small>
          : last.duration != null ? <small>{t("schedTook", { time: took(last.duration, last.duration < 10 ? 2 : 0) })}</small> : null}
      </>
    );
  }
  return (
    <>
      {body}
      {missed.map((m) => (
        <small key={m.job} className="busy" title={m.text}>{(entry.jobs.length > 1 ? name(m.job) + " · " : "") + t("schedMissed", { days: days(m.dates) })}</small>
      ))}
    </>
  );
}

export function Tab({ list, known, others, words: states, badges, actions, read, error, query }: {
  list: List | null; known: Model[]; others: Model[]; words: Record<string, string>; badges: Record<string, string>;
  actions: Actions; read: (next?: List) => Promise<void>; error: string;
  /** The search of the other tab, in small letters. */
  query: string;
}) {
  const [dialog, setDialog] = useState<"" | "on" | "airflow">("");
  const [failed, setFailed] = useState("");
  const [busy, setBusy] = useState(false);
  const [edited, setEdited] = useState<Edited | null>(null);
  /** What was about to happen when something was not saved. */
  const [asking, setAsking] = useState<{ then: () => void } | null>(null);
  const dirty = useRef(false);
  const leave = (then: () => void) => (dirty.current ? setAsking({ then }) : then());
  // A link or another tab of this page would take the form with it.
  useEffect(() => {
    const guard = (e: MouseEvent) => {
      const away = (e.target as Element).closest<HTMLElement>("a[href], [data-bar=page] button");
      if (!dirty.current || !away) return;
      e.preventDefault();
      e.stopPropagation();
      setAsking({ then: () => away.click() });
    };
    // Reload and Back leave the page, where only the browser can ask.
    const unload = (e: BeforeUnloadEvent) => { if (dirty.current) e.preventDefault(); };
    document.addEventListener("click", guard, true);
    addEventListener("beforeunload", unload);
    return () => { document.removeEventListener("click", guard, true); removeEventListener("beforeunload", unload); };
  }, []);
  useMe();
  const frame = useFrame(list, read, [...known, ...others], () => setDialog("airflow"));
  if (!list) return error ? <p className="scFail" role="alert">{error}</p> : <p className="mu">{t("fieldReading")}</p>;
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    try {
      const found = (await work()) as { saved?: boolean; problems?: { text: string }[] } | undefined;
      // Only the schedule list is drawn from the answer; the others are read anew.
      await read(found && "entries" in found ? (found as unknown as List) : undefined);
      setFailed(found?.saved === false ? (found.problems ?? []).map((x) => x.text).join("\n") : "");
    } catch (e) {
      if (e instanceof Failed && e.conflict) await read();
      setFailed((e as Error).message);
    }
    setBusy(false);
  };
  const rowOf = (m: Model): JobRow => ({
    id: m.id, kind: m.kind, name: m.name, // As the run says it: what the jobs list adds of the schedule has its own columns here.
    badge: "state result " + (m.was ?? m.state) + badges[m.was ?? m.state], label: states[m.was ?? m.state] ?? "",
    tables: m.targets.map((x) => x.table), href: m.href,
  });
  // Also of a job which was run and never applied: it may have a schedule.
  const rows = [...others, ...known].map(rowOf);
  const byId = new Map(rows.map((r) => [r.id, r]));
  const after = new Map([...others, ...known].map((m) => [m.id, (m.job?.after ?? []).map((id) => byId.get(id)?.name ?? id)]));
  const name = (job: string) => byId.get(job)?.name ?? job;
  const hrefOf = (job: string) => byId.get(job)?.href ?? (list.registered.includes(job) ? "/?job=" + encodeURIComponent(job) : null);
  const silent = list.warnings.find((w) => w.code === "scheduleNoTick");
  const broken = list.warnings.find((w) => w.code === "scheduleBroken");
  const clock = list.warnings.find((w) => w.code === "scheduleClock");
  const entries = list.entries.filter((e) => e.key !== "maintain");
  const save = (changes: object, timezone?: string) => call("save", { revision: list.revision, changes, timezone });
  const turnOff = () => void act(async () => { const found = await call<{ by_hand: string | null }>("off"); if (found.by_hand) window.alert(found.by_hand); });
  const turnsOn = can("schedule_on"), pauses = can("schedule_pause");
  const menu = (
    <Menu list={list} airflow={() => setDialog("airflow")} turnOff={silent && list.switched && can("schedule_off") ? turnOff : undefined}
      pauseAll={pauses ? (resume) => void act(() => call(resume ? "resume" : "pause", { every: true })) : undefined} />
  );
  // Every job is a row, also one without a schedule of its own.
  const scheduled = new Set(entries.filter((e) => e.key !== "all").map((e) => e.name));
  const together = entries.find((e) => e.key === "all");
  const without = [
    ...list.registered.filter((id) => !scheduled.has(id)).map((id) => ({ key: id, job: id as string | null, row: byId.get(id) })),
    // One with a schedule stands above already, and stands once.
    ...others.filter((m) => (m.kind === "file" && !list.registered.includes(m.id) && !scheduled.has(m.id)) || m.kind === "draft")
      .map((m) => ({ key: m.kind === "draft" ? "draft:" + m.id : m.id, job: m.kind === "draft" ? null : m.id, row: rowOf(m) })),
  ];
  // The search is that of the list of jobs: a name, an ID or a table.
  const holds = (...words: string[]) => !query || words.join("\n").toLowerCase().includes(query);
  const found = (job: string) => holds(job, name(job), ...(byId.get(job)?.tables ?? []));
  const shownEntries = entries.filter((e) => (e.key === "all" ? holds(t("schedAllJobs")) || e.jobs.some(found) : holds(e.name, name(e.name), ...e.tables)));
  const shownWithout = without.filter(({ job, row }) => holds(job ?? "", row?.name ?? job!, ...(row?.tables ?? [])));
  const open = (next: Edited) => leave(() => {
    dirty.current = false;
    setEdited(next);
  });
  const shut = () => leave(() => {
    dirty.current = false;
    const key = edited!.key;
    setEdited(null);
    setTimeout(() => focusOf("sched:edit:" + key));
  });
  const saved = () => void read();
  // The row shows what was saved, and the keyboard is back on its button.
  const done = async () => {
    const key = edited!.key;
    dirty.current = false;
    await read();
    setEdited(null);
    setTimeout(() => focusOf("sched:edit:" + key));
  };
  const chosen = edited && entries.find((e) => e.name === edited.key);
  const runs = (job: string, all: boolean, title: string, running: boolean) => running && !all
    ? can("line", { op: "stop" }) && <button type="button" className="bt" data-f={"sched:stop:" + job} aria-label={t("lineStopOf", { job: title })} onClick={() => actions.stop(job)}>{t("lineStop")}</button>
    : can(all ? "run_all" : "start") && <button type="button" className="bt" data-f={"sched:run:" + job} aria-label={t("schedRunNow") + " · " + title} disabled={running} onClick={() => (all ? actions.runAll() : actions.run(job))}>{t("schedRunNow")}</button>;
  const running = (job: string) => entries.find((e) => e.name === job)?.state === "running" || !!byId.get(job)?.badge.includes("running");
  return (
    <>
      {frame.head ?? <Head list={list} choice={frame.choice} busy={busy} turnOn={() => setDialog("on")} turnOff={turnOff} menu={menu} />}
      {frame.above}
      {broken && <p className="scBox bad" role="alert">{broken.text}</p>}
      {clock && <p className="scBox warn" role="status">{t("scheduleClock", { was: moment(clock.was!, list.timezone), time: moment(clock.time!, list.timezone) })}</p>}
      {(failed || error) && <p className="scFail" role="alert">{failed || error}</p>}
      <div className="wrap card">
        <table className="scTable" aria-label={t("schedTitle")}>
          <thead>
            <tr>
              <th scope="col">{t("status")}</th><th scope="col">{t("job")}</th>
              {!edited && <th scope="col">{t("targetTables")}</th>}
              <th scope="col">{t("schedTitle")}</th>{!frame.column && <th scope="col">{t("schedNext")}</th>}
              {!edited && <th scope="col">{t("schedLast")}</th>}
              <th scope="col">{frame.column?.title ?? t("schedSwitch")}</th><th><span className="sr">{t("actions")}</span></th>
            </tr>
          </thead>
          <tbody>
            {shownEntries.map((entry) => {
              const all = entry.key === "all";
              const row = all ? undefined : byId.get(entry.name);
              const title = all ? t("schedAllJobs") : name(entry.name);
              const paused = !!list.paused[entry.name];
              const last = entry.last?.status;
              const at: Edited = { key: entry.name, job: entry.name, all, title, tables: entry.tables, href: all || gone(entry) ? null : hrefOf(entry.name) };
              return (
                <tr key={entry.key} data-job={entry.name} className={edited?.key === at.key ? "chosen" : undefined}>
                  <td data-label={t("status")}>{running(entry.name) ? <span className="chip result o">{t("running")}</span>
                    : last ? <span className={"chip result " + (last === "success" ? "g" : last === "stopped" ? "" : last === "held" ? "w" : "r")}>{t(statusKey(last))}</span>
                    : row ? <span className={row.badge}>{row.label}</span>
                    : all && !known.some((m) => m.last && entry.jobs.includes(m.id)) ? <span className="chip result dashed">{t("notRunYet")}</span> : "–"}</td>
                  <th scope="row"><JobName title={title} href={at.href} />{!all && title !== entry.name && <small>{entry.name}</small>}</th>
                  {!edited && <td className="scOf2" data-label={t("targetTables")}>{all ? t("schedJobCount", { count: entry.jobs.length }) : entry.tables.map((x) => <div key={x}>{marked(x)}</div>)}</td>}
                  <td data-label={t("schedTitle")}><b>{words(...parts(entry.timing))}</b>{all ? <small>{t("runAll")}</small> : <Also list={list} job={entry.name} after={after.get(entry.name) ?? []} />}</td>
                  {!frame.column && <td data-label={t("schedNext")}><Next list={list} entry={entry} /></td>}
                  {!edited && <td className="scLast" data-label={t("schedLast")}><Last list={list} entry={entry} name={name} /></td>}
                  <td data-label={frame.column?.title ?? t("schedSwitch")}>{frame.column ? frame.column.cell(entry.key) : !gone(entry) && <Switch name={"sched:switch:" + entry.name} label={t("schedSwitchOf", { job: title })} on={!paused} busy={busy}
                    flip={() => void act(() => call(paused ? "resume" : "pause", { job: entry.name })).then(() => focusOf("sched:switch:" + entry.name))} />}</td>
                  <td className="actions"><RowButton row={at} add={false} chosen={edited?.key === at.key} open={() => open(at)} /></td>
                </tr>
              );
            })}
            {shownWithout.map(({ key, job, row }) => {
              const title = row?.name ?? job!;
              const at: Edited = { key, job, title, tables: row?.tables ?? [], href: row ? row.href : hrefOf(job!) };
              const inAll = !!job && !!together?.jobs.includes(job);
              return (
                <tr key={"none:" + key} data-job={key} className={edited?.key === key ? "chosen" : undefined}>
                  <td data-label={t("status")}>{row ? <span className={row.badge}>{row.label}</span> : "–"}</td>
                  <th scope="row"><JobName title={title} href={at.href} /></th>
                  {!edited && <td className="scOf2" data-label={t("targetTables")}>{at.tables.map((x) => <div key={x}>{marked(x)}</div>)}</td>}
                  <td data-label={t("schedTitle")}><b>{after.get(job ?? "")?.length ? t("schedAfterJob", { job: after.get(job!)!.join(", ") }) : t("schedNoEntry")}</b>{inAll && <small>{t("schedInAll")}</small>}</td>
                  {!frame.column && <td data-label={t("schedNext")}>–</td>}
                  {!edited && <td data-label={t("schedLast")}>–</td>}
                  <td data-label={frame.column?.title ?? t("schedSwitch")}>{frame.column?.cell("job." + key)}</td>
                  <td className="actions"><RowButton row={at} add chosen={edited?.key === key} open={() => open(at)} /></td>
                </tr>
              );
            })}
            {!entries.length && !without.length && !broken && <tr><td colSpan={8} className="mu">{t("schedNone")}</td></tr>}
            {!!query && !shownEntries.length && !shownWithout.length && !!(entries.length + without.length) && <tr><td colSpan={8} className="mu">{t("noMatchJob")}</td></tr>}
          </tbody>
        </table>
      </div>
      <CareCard list={list} busy={busy} why={entries.some((e) => e.timing.startsWith("every"))}
        save={(maintain, zone) => void act(() => save({ maintain }, zone))} />
      {edited && (
        <Side edited={edited} off={!list.on} close={shut} saved={saved} done={() => void done()} hrefOf={hrefOf}
          unsaved={(is) => { dirty.current = is; }} stamp={JSON.stringify(chosen?.halt ?? null)}
          act={edited.job && (edited.all || list.registered.includes(edited.job)) ? <div className="scRun">{runs(edited.job, !!edited.all, edited.title, running(edited.job))}</div> : null}
          register={edited.job && !edited.all && byId.get(edited.job)?.kind === "file" && !list.registered.includes(edited.job) && can("register")
            ? () => actions.register(edited.job!).then(() => read()) : undefined} />
      )}
      {asking && <Unsaved keep={() => setAsking(null)} drop={() => { dirty.current = false; setAsking(null); asking.then(); }} />}
      {dialog === "on" && turnsOn && <TurnOn close={() => setDialog("")} done={() => void read()} />}
      {dialog === "airflow" && <Airflow jobs={list.registered.map((id) => ({ id, name: name(id) }))} from={frame.column ? "" : undefined} on={!frame.column && list.on} taken={() => void read()} close={() => setDialog("")} />}
    </>
  );
}
