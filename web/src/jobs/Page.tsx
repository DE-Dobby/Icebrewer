import { Fragment, memo, type ReactNode } from "react";
import { gapText } from "../steps/collect/gap.ts";
import { composing, num } from "../core/values.ts";
import { lang, t } from "../core/i18n.ts";
import { can, useMe } from "../core/can.ts";
import { rdShort } from "../core/runDate.ts";
import { dayText, waitText } from "../ui/range.ts";
import { inRed, Part } from "../ui/Part.tsx";
import { Shape } from "../ui/Shape.tsx";
import { ago, changeText, cutSaid, resumeRest, day, draftTime, elapsed, exact, length, needsAttention, groups, holding, part, runHref, progress, stepCount, rowsText, section } from "./model.ts";
import type { DraftBy } from "../api/types.ts";
import type { Filter, Model, Section, State } from "./model.ts";
import * as page from "./state.ts";
import { Notices } from "./Notices.tsx";
import type { List } from "../schedule/api.ts";
import type { Schedule } from "../schedule/part.ts";

const labels = (): Record<State, string> => ({
  success: t("success"),
  failed: t("failed"),
  partial: t("partialRun"),
  running: t("running"),
  interrupted: t("interrupted"),
  waiting: t("waiting"),
  notrun: t("notRunYet"),
  notsaved: t("notSaved"),
  differs: t("fileDiffers"),
  not_run: t("not_run"),
  stopped: t("runStopped"),
  held: t("held"),
  overdue: t("overdueState"),
  left: t("not_run"),
  halted: t("haltedState"),
});
/** The badge of each state, as on the history page. A job which runs has the
 * bear and orange words instead. */
const badges: Record<State, string> = {
  success: " chip result g", held: " chip result w", failed: " chip result r", partial: " chip result r", interrupted: " chip result r",
  waiting: " chip result o", retrying: " chip result o", running: "", not_run: " chip result dashed",
  notrun: " chip result dashed", differs: " chip result dashed", notsaved: " chip result unsaved",
  stopped: " chip result", halted: " chip result o",
  overdue: " chip result", left: " chip result dashed",
} as Record<State, string>;

/** A time of the schedule in its zone, as the column beside it says times,
 * with the date where that is not today. */
function clock(at: string, zone?: string | null) {
  const day = (date: Date) => date.toLocaleDateString(lang(), { month: "short", day: "numeric", timeZone: zone || undefined });
  const time = new Date(at).toLocaleTimeString(lang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: zone || undefined });
  const date = day(new Date(at));
  return date === day(new Date()) ? time : date + " " + time;
}
const overdueReasons = () => ({ off: t("overdueOff"), unstarted: t("overdueUnstarted"), asleep: t("overdueAsleep"), waiting: t("overdueWaiting") });

/** What the row says of a state which its run does not. */
function said(m: Model): ReactNode {
  const r = m.last;
  if (m.state === "stopped") return <span key="state" className="sub said">{m.job?.failure_reason || t("stoppedByYou")}</span>;
  if (m.state === "held" && r?.held)
    return <span key="state" className="sub said warn">{t("heldRows", { table: r.held.table, from: num(r.held.rows[0]), to: num(r.held.rows[1]) })}</span>;
  if (m.state === "left")
    return <span key="state" className="sub said">{m.good ? t("leftRun", { time: ago(new Date(m.good), true) }) : t("leftNever")}</span>;
  if (m.state === "overdue" && m.due) {
    const why = m.due.reason && overdueReasons()[m.due.reason as keyof ReturnType<typeof overdueReasons>];
    return <span key="state" className="sub said">{[t("overdueLine", { time: clock(m.due.due, m.due.zone) }), why].filter(Boolean).join(" · ")}</span>;
  }
  return null;
}

function JobCell({ m, open }: { m: Model; open: boolean }) {
  // The same words before and after the first run: the file name without .yaml.
  // A file name that cannot be a job ID gets a made-up one, which nobody should have to read.
  const registered = m.kind === "job" || m.kind === "file";
  const made = registered && m.file && /^job_[0-9a-f]{16}$/.test(m.id);
  const draft = m.draft as { saved_at: string; path?: string | null; by?: DraftBy };
  // Another person's draft says whose it is.
  const whose = draft?.by?.other ? " · " + draft.by.name : "";
  const short =
    registered && !made
      ? m.id
      : m.kind === "draft" && !draft.path
        ? m.twin ? m.file : m.name
        : m.file.replace(/\.ya?ml$/i, "");
  const r = m.last;
  const line = (key: string, text: string, cls = "") => (
    <span key={key} className={"sub " + cls}>{text}</span>
  );
  const live = r?.status === "running" && m.state === "running" ? progress(r) : null;
  const count = live ? stepCount(r!) : "";
  const e = m.entry;
  return (
    <>
      {m.href ? (
        <a className="title" data-f="title" href={m.href}>{m.name}</a>
      ) : (
        <span className="title">{m.name}</span>
      )}
      {short !== m.name && <span className="ident">{short}</span>}
      {/* Which version runs matters only where the file says something else. */}
      {!!m.job?.version && m.job.changed && <span className="chip ver">v{m.job.version}</span>}
      {m.state === "waiting" ? (
        r?.retry ? (
          <>
            {line("state", m.job!.failure_reason!, "bad")}
            {line("retry", waitText(r.retry))}
          </>
        ) : e ? line("state", [e.why, e.scheduled ? t("lineSchedule") : ""].filter(Boolean).join(" · "), "why") : null
      ) : m.state === "running" ? (
        <>
          {e?.done != null && (
            <span className="bar" role="progressbar" aria-label={m.name} aria-valuemin={0} aria-valuemax={100}
              aria-valuenow={Math.round(e.done * 100)}>
              <i style={{ width: e.done * 100 + "%" }} />
            </span>
          )}
          {[e?.left, e?.scheduled ? t("lineSchedule") : ""].some(Boolean) &&
            line("left", [e?.left, e?.scheduled ? t("lineSchedule") : ""].filter(Boolean).join(" · "))}
          {live && (
            <span key="progress" className="sub line" data-tip={live}>
              <span>{live.slice(0, live.length - count.length)}</span><span className="count">{count}</span>
            </span>
          )}
        </>
      ) : ["failed", "partial", "interrupted", "not_run"].includes(m.state) ? (
        line(
          "state",
          m.job!.failure_reason || (m.state === "interrupted" ? t("interruptedReason") : t("listReasonStepFailed")),
          "said bad",
        )
      ) : said(m)}
      {m.halt && (
        <span key="halt" className="sub halt">
          <span title={m.halt.reason ?? undefined}>{t("haltedLine")}{m.halt.reason ? " · " + m.halt.reason : ""}</span>
          {can("schedule_resume") && (
            <button type="button" data-op="schedule-resume" data-f="schedule-resume">{t("haltedResume")}</button>
          )}
        </span>
      )}
      {!!r?.needs_reconciliation?.length &&
        m.kind !== "update" &&
        line("reconcile", t("reconcileTables", { tables: r.needs_reconciliation.join(", ") }), "bad")}
      {m.kind === "update" && line("update", t("differentJob", { job: m.info!.update }))}
      {m.kind === "draft"
        ? line("draft", t("draftSavedAt", { time: draftTime(draft) }) + whose, "draftMark")
        : m.draft && line("draft", t("draftLabel") + " · " + draftTime(draft) + whose, "draftMark")}
      {m.job?.changed && line("changed", t("changed"), "note")}
      {!!m.job?.next?.length && line("next", t("runsNext", { jobs: m.job.next.map(id => page.store.get().known?.find(x => x.id === id)?.name ?? id).join(", ") }))}
      {m.job?.range && (
        <button type="button" className="rangeLink" data-op="range" data-f="range">
          {t("rgShow", { first: dayText(m.job.range.first, m.job.range.last), last: dayText(m.job.range.last, m.job.range.first) })}
        </button>
      )}
      {m.kind !== "line" && <Tables m={m} open={open} />}
    </>
  );
}

const shownTargets = (m: Model, open: boolean) =>
  m.targets.length > 3 && !open ? m.targets.slice(0, 3) : m.targets;

/** The job's steps as small drawings, in their order. */
function FlowCell({ m }: { m: Model }) {
  if (!m.flow?.length) return null;
  return (
    <span className="chain" aria-hidden="true">
      {m.flow.map((kind, i) =>
        kind === "more" ? <em key={i}>…</em> : <Shape key={i} kind={kind} />,
      )}
    </span>
  );
}

function Fold({ m, open }: { m: Model; open: boolean }) {
  if (m.targets.length <= 3) return null;
  return (
    <button type="button" className="fold" data-f="fold" aria-expanded={open}>
      {open ? t("fewerTables") : t("moreTables", { count: num(m.targets.length - 3) })}
    </button>
  );
}

/** The tables of a job and what they hold, under its name. */
function Tables({ m, open }: { m: Model; open: boolean }) {
  const r = m.last;
  const targets = shownTargets(m, open);
  if (!targets.length) return null;
  const failed = ["failed", "partial", "interrupted", "not_run", "stopped", "held"].includes(m.state);
  const loaded =
    m.kind !== "update" &&
    r &&
    (r.tables_total! > 1 || r.tables_loaded! > 0) &&
    (r.status === "partial" || r.status === "running" || r.tables_loaded! < r.tables_total!) &&
    r.status !== "success";
  // Said where no count tells that the tables are as they were.
  let kept = false;
  const pairs = targets.map((target, i) => {
    const count = target.rows == null ? "" : rowsText(target.rows);
    // A change belongs to the run that made it. Otherwise say how old the count is.
    let change =
      // What emptied a table is said below, once.
      target.rows == null || (target.run_id === r?.run_id && target.rows === 0 && Number(target.deleted) > 0)
        ? ""
        : target.run_id === r?.run_id
          ? changeText(target)
          : target.started && !failed && m.state !== "left"
            ? t("countFrom", { time: ago(new Date(target.started), true) })
            : "";
    // Of one which did not run, the line says since when; its counts are enough.
    if (change === t("sameRowCount") || m.state === "left") change = "";
    const before = failed && count && target.run_id !== r?.run_id && target.started;
    if (before) kept = true;
    return (
      <div className="pair" key={i}>
        <span className="tname">{target.table}</span>{(count || change) && " "}
        {before
          ? <span className="count">{t("keptRows", { time: day(new Date(target.started!)), rows: count })}</span>
          : count && <span className="count">{count}</span>}
        {change && <small>{change}</small>}
      </div>
    );
  });
  // Without a count there is nothing to set beside a name: one line for all.
  const bare = targets.every((x) => x.rows == null && !x.gap);
  return (
    <div className={"rows" + (bare ? " bare" : targets.length === 1 ? " one" : "")}>
      {pairs}
      {!kept && m.state !== "left" && ran(r, targets)}
      {targets.map((x) => x.gap && (
        <small key={x.table} className="warnText">
          {gapText(x.gap, x.table)} {m.href && can("run") && <a href={m.href + "&rebuild"}>{t("tablesFromStart")}</a>}
        </small>
      ))}
      {/* That none of them was loaded says the line which keeps them. */}
      {loaded && m.state !== "left" && !(failed && !r.tables_loaded && !r.needs_reconciliation) && (
        <small className="loaded">
          {t("loadedSummary", { loaded: num(r.tables_loaded), total: num(r.tables_total) })}
        </small>
      )}
      <Fold m={m} open={open} />
    </div>
  );
}

/** How the last run left its tables, where that is not plain from the counts:
 * nothing new, a table emptied by an empty result, or a run which changed none. */
function ran(r: Model["last"], targets: ReturnType<typeof shownTargets>) {
  if (!r) return null;
  const emptied = targets.filter((x) => x.run_id === r.run_id && x.rows === 0 && Number(x.deleted) > 0);
  if (emptied.length)
    return emptied.map((x) => <small key={x.table} className="ran warnText" data-ran="emptied">{t("listEmptied", { count: rowsText(Number(x.deleted)) })}</small>);
  if (r.status === "success" && r.nothing_new) return <small className="ran" data-ran="nothing">{t("listNothingNew")}</small>;
  if (r.status === "failed" && !r.tables_loaded && !r.needs_reconciliation)
    return <small className="ran" data-ran="kept">{t("listKept")}</small>;
  return null;
}

function LastCell({ m }: { m: Model }) {
  const r = m.last;
  if (m.kind === "line") return "–";
  if (!r) return t("notYet");
  const started = new Date(r.started),
    live = r.status === "running";
  const waits = live && !!r.retry;
  const running = live && !waits;
  const time = waits ? "" : live
    ? t("soFar", { time: length(elapsed(r)) })
    : r.duration == null || r.status === "not_run"
      ? ""
      : length(r.duration);
  return (
    <>
      {/* While it runs, how long it has been is all there is to say. */}
      <time tabIndex={0} data-f="time" className={running ? "duration" : undefined} dateTime={r.started} data-tip={exact(started)}>
        {running ? time : ago(started)}
        <span className="sr">{", " + exact(started)}</span>
      </time>
      {r.run_date && <small>{t("rdName") + " " + rdShort(r.run_date)}</small>}
      {!running && <small className="duration">{time}</small>}
    </>
  );
}

function HistoryCell({ m }: { m: Model }) {
  if (m.kind === "line") return null;
  const words = labels();
  return (
    <div
      className="history"
      role="group"
      aria-label={m.history.length ? t("historyOf", { job: m.name }) : t("never")}
    >
      {Array.from({ length: Math.max(0, 7 - m.history.length) }, (_, i) => (
        <span className="none" aria-hidden="true" key={"none" + i}><i /></span>
      ))}
      {m.history.map((r, i) => {
        // The run which waits is the newest one, and neither runs nor has ended.
        const waits = !!m.last?.retry && i === m.history.length - 1;
        const text = [
          r.run_date ? t("rdName") + " " + r.run_date : "",
          waits ? t("rtState") : words[r.stopped ? "stopped" : r.status],
          exact(new Date(r.started)),
          r.status === "running" || r.status === "not_run" ? "" : length(r.duration),
        ]
          .filter(Boolean)
          .join(" · ");
        return (
          <a
            key={r.run_id}
            data-run={waits ? "retrying" : r.stopped ? "stopped" : r.status}
            data-f={"run-" + r.run_id}
            tabIndex={i === m.history.length - 1 ? 0 : -1}
            href={runHref(m.id, r.run_id)}
            aria-label={text}
            data-tip={text}
          >
            <i />
          </a>
        );
      })}
    </div>
  );
}

/** The action controls stay in place so a focused one survives an update. */
function ActionsCell(props: { m: Model; menuOpen: boolean; busy: boolean; leaving: boolean }) {
  return section(props.m) === "rest" ? <RestActions {...props} /> : <LineActions {...props} />;
}

/** Of a job which runs or waits, also of another project. */
function LineActions({ m, menuOpen, leaving }: { m: Model; menuOpen: boolean; leaving: boolean }) {
  const e = m.entry;
  const button = (op: string, label: string, of: string, night?: boolean) => (
    <button type="button" className="run" data-night={night || undefined} data-line={op} data-f={op} aria-label={of} disabled={leaving && op !== "stop"}>{label}</button>
  );
  const logs = m.href && m.history.length ? runHref(m.id) : null;
  return (
    <>
      {e && (m.state === "running" || e.night) && e.stopping && <span role="status" data-night={e.night || undefined}>{t("lineStopping")}</span>}
      {e && (m.state === "running" || e.night) && e.stoppable && !e.stopping && can("line", { op: "stop" }) && (e.night
        ? button("stop", t("lineStopNight"), t("lineStopNightOf", { job: m.name }), true)
        : button("stop", t("lineStop"), t("lineStopOf", { job: m.name })))}
      {e && m.state === "waiting" && e.place !== 1 && can("line", { op: "first" }) && button("first", t("lineFirst"), t("lineFirstOf", { job: m.name }))}
      {e && m.state === "waiting" && can("line", { op: "cancel" }) && button("cancel", t("connCancel"), t("lineCancelOf", { job: m.name }))}
      {m.state === "running" && m.href && m.last?.status === "running" && (
        <>
          {" "}
          <a className="view" data-f="view" href={runHref(m.id, m.last.run_id)}>{t("docShow")}</a>
        </>
      )}
      {" "}
      <button type="button" className={"more" + (m.href ? "" : " none")} aria-expanded={menuOpen && !!m.href}
        aria-label={t("jobActions", { job: m.name })}>⋯</button>
      <div className="menu" hidden={!menuOpen || !m.href}>
        {m.href && <a data-f="open" href={m.href}>{t("openEditor")}</a>}
        {logs && <a data-f="history" href={logs}>{t("runHistory")}</a>}
      </div>
    </>
  );
}

function RestActions({ m, menuOpen, busy }: { m: Model; menuOpen: boolean; busy: boolean }) {
  const { resuming, night, allGoing } = page.store.use();
  const attention = needsAttention(m.state);
  const broken = ["failed", "partial", "interrupted"].includes(m.state);
  // A run which failed or was stopped goes on from what it had.
  const resume = m.kind === "job" && (broken || m.state === "stopped") && !!m.last?.resume?.available && can("resume_run");
  let target: string | null = null,
    text = "",
    op: string | null = null;
  const runs = can("start", m.kind === "file" ? { filename: m.file } : undefined);
  if (m.kind === "update") [op, text] = ["register", t("updateRegistration")];
  else if (m.kind === "draft") [target, text] = [m.href, t("continueDraft")];
  else if (m.state === "held" && m.last) [target, text] = [runHref(m.id, m.last.run_id), t("heldCheck")];
  // A held-back job has nothing to fix of its own.
  else if (broken && can("save")) [target, text] = [m.href + "&fix", t("fixStep")];
  else [op, text] = [m.kind === "file" ? "run-file" : "start", m.draft ? t("draftRunSaved") : t("run")];
  // A dated job which failed on one day must still be able to run another.
  const dated = !!(m.job?.run_date ?? m.info?.run_date) && (m.kind === "job" || m.kind === "file");
  if (dated && attention && m.state !== "held")
    [op, text] = [m.kind === "file" ? "run-file" : "start", m.draft ? t("draftRunSaved") : t("run")];
  if (op === "register" ? !can("register") : !runs) op = null;
  const linkText = dated && target && op && m.state !== "held" ? t("fixStep") : text;
  // Where the run is resumed here, a run of its own is in the menu.
  let apart: string | null = null;
  if (resume) {
    apart = dated && op ? op : null;
    [op, text] = ["resume", t("resumeJob")];
  }
  // A failed row without a run of its own has one in its menu.
  else if (broken && target && !op && runs) apart = m.kind === "file" ? "run-file" : "start";
  const disabled = busy || (resume && (night || allGoing || resuming === m.last!.run_id));
  const items: React.ReactNode[] = [];
  if (m.kind === "job" || m.kind === "file") {
    items.push(<a data-f="open" key="open" href={m.href!}>{t("openEditor")}</a>);
    if (m.history.length)
      items.push(
        <a data-f="history" key="history" href={runHref(m.id)}>
          {t("runHistory")}
        </a>,
      );
  }
  const item = (name: string, label: string, props: object = {}) =>
    items.push(
      <button type="button" data-op={name} data-f={name} key={name} disabled={busy} {...props}>
        {label}
      </button>,
    );
  if (apart) item(apart, m.draft ? t("draftRunSaved") : t("run"), { "data-id": m.id });
  if (dated && attention && m.last?.run_date && runs) item("restart", t("startOver"));
  if (m.kind === "file" && can("register")) item("register", t("registerOnly"));
  if (m.kind === "job" && can("delete")) item("delete", t("remove"), { className: "remove", "data-id": m.id });
  const link = (
    <a
      key="link"
      className={"primary" + (target && attention ? (m.state === "held" ? " check" : " fix") : "")}
      hidden={!target}
      href={target ?? undefined}
      aria-label={target ? linkText + " · " + m.name : undefined}
    >
      {target ? linkText : null}
    </a>
  );
  const button = (
    <button
      key="run"
      type="button"
      className={"run" + (m.draft && !resume ? " saved" : "") + (resume && m.state !== "stopped" ? " again" : "")}
      hidden={!op}
      data-op={op ?? undefined}
      data-id={op ? m.id : undefined}
      aria-label={op ? text + " · " + m.name : undefined}
      disabled={!!op && disabled}
    >
      {op ? text : null}
    </button>
  );
  return (
    <>
      {/* Resume comes first where it stands. */}
      {resume ? <>{button}{" "}{link}</> : <>{link}{button}</>}{" "}
      <button
        type="button"
        className={"more" + (items.length ? "" : " none")}
        aria-expanded={menuOpen && !!items.length}
        aria-label={t("jobActions", { job: m.name })}
      >
        ⋯
      </button>
      <div className="menu" hidden={!menuOpen || !items.length}>{items}</div>
    </>
  );
}

const Row = memo(function Row(props: { m: Model; open: boolean; menuOpen: boolean; busy: boolean; leaving: boolean; plan: List | null; part: Schedule | null }) {
  const { m, open, menuOpen, busy, leaving, plan, part: Sched } = props;
  useMe();
  return (
    <tr
      data-id={m.key}
      role="row"
      data-file={m.info ? m.file : undefined}
      data-state={m.state}
      data-running={groups.running(m)}
      className={m.targets.length > 1 ? "multi" : ""}
    >
      <td role="cell" className="stateCell">
        <span className={"state result " + m.state + badges[m.state]}>
          {m.state === "running" && (
            <i aria-hidden="true"><svg viewBox="-42 -92 84 102"><use href="#art-bear" /></svg></i>
          )}
          {(m.state === "waiting" && m.entry?.where) || (m.entry?.checks && m.state === "running" ? t("flowCalculating") : needsAttention(m.state) && m.job?.last?.stopped ? t("runStopped") : labels()[m.state])}
        </span>
      </td>
      <th scope="row" role="rowheader" className="jobCell"><JobCell m={m} open={open} /></th>
      <td role="cell" className="flowCell"><FlowCell m={m} /></td>
      <td role="cell" className="plan">{Sched && m.kind === "job" ? <Sched.Cell list={plan} job={m.id} after={m.job?.after?.map((id) => page.store.get().known?.find((x) => x.id === id)?.name ?? id)} /> : "–"}</td>
      <td role="cell" className="last"><LastCell m={m} /></td>
      <td role="cell" className="history-col"><HistoryCell m={m} /></td>
      <td role="cell" className="actions"><ActionsCell m={m} menuOpen={menuOpen} busy={busy} leaving={leaving} /></td>
    </tr>
  );
});

function Empty() {
  const { empty, exampleBusy } = page.store.use();
  useMe();
  return (
    <tr className="empty" role="row">
      <td role="cell" colSpan={7}>
        {empty === "noMatch" ? (
          <p>{t("noMatchJob")}</p>
        ) : (
          <div className="blank">
            <div className="shapes" aria-hidden="true">
              <Shape kind="file" /><i /><Shape kind="filt" /><i /><Shape kind="load" />
            </div>
            <p>{t("noJobs")}</p>
            {can("example") && (
              <>
                <button
                  type="button"
                  id="startExample"
                  disabled={exampleBusy}
                  onClick={e => page.startExample(e.currentTarget)}
                >
                  {t("startExample")}
                </button>
                <div className="note">{t("startNote")}</div>
                <button
                  type="button"
                  id="startSearch"
                  onClick={() => {
                    location.href = "/?file=search.yaml&new&docsearch=1";
                  }}
                >
                  {t("dsTitle")}
                </button>
              </>
            )}
          </div>
        )}
      </td>
    </tr>
  );
}

const inRow = (sentence: ReactNode) => (
  <tr role="row">
    <td role="cell" colSpan={7}>{inRed(sentence)}</td>
  </tr>
);

/** The other columns, each hidden where the page has no room for it. */
const Blank = () => ["flowCell", "plan", "last", "history-col", "actions"].map(name => <td className={name + " spacer"} aria-hidden="true" key={name} />);

/** The name of a part of the list, and what stands under it. */
function Heading({ of, count, room }: { of: Section; count: number; room: string }) {
  const text = of === "running" ? t("running") : of === "waiting" ? t("lineWaiting") + " " + num(count) : t("lineRest");
  return (
    <>
      <tr role="row" className="part" data-part={of}>
        <th role="rowheader" scope="rowgroup" colSpan={2}>{text}</th>
        <Blank />
      </tr>
      {of === "running" && (!count || room) && (
        <tr role="row" className="room">
          <td role="cell" colSpan={2}><span role="status">{room || t("lineNone")}</span></td>
          <Blank />
        </tr>
      )}
    </>
  );
}

function Rows() {
  const { rows, unfolded, menuKey, busy, leaving, empty, room, plan, schedule } = page.store.use();
  const count = (of: Section) => rows.filter(m => part(m) === of).length;
  // A list where nothing happens needs no parts.
  const parts = count("rest") < rows.length;
  return (
    <tbody
      id="items"
      role="rowgroup"
      onClick={e => {
        const button = (e.target as Element).closest("button");
        if (button) page.press(button);
      }}
      onKeyDown={page.walkHistory}
    >
      {(["running", "waiting", "rest"] as const).map(of => (
        <Fragment key={of}>
          {parts && (of === "running" || count(of) > 0) && <Heading of={of} count={count(of)} room={room} />}
          {rows.filter(m => part(m) === of).map(m => (
            <Part key={m.key} resetKey={m} wrap={inRow}>
              <Row m={m} plan={plan} part={schedule} open={unfolded.has(m.key)} menuOpen={menuKey === m.key} busy={busy.has(m.key)}
                leaving={!!m.entry && leaving.has(m.entry.id)} />
            </Part>
          ))}
        </Fragment>
      ))}
      {empty && <Empty key={empty} />}
    </tbody>
  );
}

const filters = (): [Filter, string, string?][] => [
  ["all", t("filterAll")],
  ["attention", t("filterAttention"), "attention"],
  ["running", t("running")],
  ["ok", t("filterOk")],
];

/** What a failed job holds back, with the two ways out. */
function Held() {
  const { rows, filter, resuming, night, allGoing, cut } = page.store.use();
  useMe();
  // A run of all jobs which was cut has its own line, with its own way on.
  const found = filter === "all" && !cut ? holding(rows) : null;
  if (!found) return null;
  const { m, count } = found;
  return (
    <div id="held" role="status">
      <b>{t(m.state === "held" ? "heldBannerWaits" : "heldBanner", { job: m.name, count: num(count) })}</b>
      <span>{m.job?.failure_reason}</span>
      <span className="sp" />
      {can("save") && <a className="bt" href={m.href + "&fix"}>{t("fixStep")}</a>}
      {/* The row offers it where the run can go on. */}
      {can("resume_run") && !m.last!.resume?.available && (
        <button type="button" className="bt p" disabled={night || allGoing || resuming === m.last!.run_id} onClick={() => page.resume(m)}>
          {resuming === m.last!.run_id ? t("running") : t("resumeJob")}
        </button>
      )}
    </div>
  );
}

/** A run of all jobs which ended before every job had its turn. It stays until
 * what it left has run, also after a reload and the next day. */
function Cut() {
  const { cut, night, nightGoing, allGoing, nightEntry } = page.store.use();
  useMe();
  if (!cut || night || nightGoing || allGoing || nightEntry) return null;
  return (
    <div id="cut" role="status">
      <b>{t("cutTitle")}</b>
      <span>{cutSaid(cut)}</span>
      <span className="sp" />
      {cut.job && <a className="bt" href={runHref(cut.job, cut.run_id)}>{t("cutSee")}</a>}
      {can("resume_all") && <button type="button" className="bt p" onClick={page.resumeCut}>{resumeRest(cut.left, cut.failed)}</button>}
    </div>
  );
}

function ScheduleTab() {
  const { schedule, plan, planError, known, rows, query } = page.store.use();
  if (!schedule) return <p className="mu">{t("fieldReading")}</p>;
  const words = labels();
  return (
    <schedule.Tab list={known ? plan : null} error={planError} read={page.readPlan} query={query}
      actions={{ run: page.runJob, runAll: page.runAll, stop: page.stopJob, register: page.register }}
      known={known ?? []} others={rows} words={words} badges={badges} />
  );
}

export function Page() {
  const state = page.store.use();
  useMe();
  const creates = can("suggest");
  return (
    <>
      <div className="heading" data-bar="page" data-tab={state.tab}>
        <h1 id="pageTitle">{t("jobs")}</h1>
        <div className="tabs" role="group" aria-label={t("jobs")}>
          {(["jobs", "schedule"] as const).map((tab) => (
            <button type="button" key={tab} aria-pressed={state.tab === tab} onClick={() => page.showTab(tab)}>
              {t(tab === "jobs" ? "railJobs" : "schedTitle")}
            </button>
          ))}
        </div>
        <div id="count" className="filters" role="group" aria-label={t("filterLabel")}>
          {filters().map(([name, label, id]) => (
            <button
              type="button"
              key={name}
              id={id}
              data-filter={name}
              className={name === "ok" ? "good" : id}
              aria-pressed={state.filter === name}
              hidden={!state.counts || (name !== "all" && !state.counts[name])}
              onClick={() => page.choose(name)}
            >
              {label}
              <b>{state.counts ? num(state.counts[name]) : null}</b>
            </button>
          ))}
        </div>
        <input
          type="search"
          id="jobSearch"
          aria-label={t("jobSearch")}
          placeholder={t("jobSearch")}
          onInput={page.search}
        />
        <Part wrap={inRed}><Notices /></Part>
        <button type="button" id="runAll" className="bt" hidden={!can("run_all") || (state.rows.length < 2 && !state.several)} disabled={state.night || state.allGoing} onClick={page.runAll}>
          {"▷ " + t("runAll")}
        </button>
        {/* The way to end a run of all jobs, whatever the search shows. */}
        {state.nightEntry?.stoppable && !state.nightEntry.stopping && can("line", { op: "stop" }) && (
          <button type="button" id="stopAll" className="bt" onClick={page.stopAll}>{t("stopAll")}</button>
        )}
        <button
          id="newJob"
          aria-label={t("newJob")}
          aria-controls="create"
          aria-expanded={state.createOpen}
          className="bt"
          hidden={!creates}
          onClick={page.toggleCreate}
        >
          {"+ " + t("newJob")}
        </button>
      </div>
      <form
        id="create"
        hidden={!creates || !state.createOpen}
        onKeyDown={e => {
          if (composing(e.nativeEvent)) return;
          if (e.key === "Escape") page.id("newJob").click();
          if (e.key === "Enter" && e.target === page.id("jobName")) {
            e.preventDefault();
            page.openWhenSuggested();
          }
        }}
        onSubmit={e => {
          e.preventDefault();
          page.openNewJob();
        }}
      >
        <label>
          {t("jobNameInput")}
          <input
            id="jobName"
            required
            autoComplete="off"
            aria-describedby="filename"
            onInput={e => page.suggest(e.currentTarget.value)}
          />
        </label>
        <button id="submitJob" className="bt p" disabled={!state.openable}>{t("openJob")}</button>
        <output id="filename" htmlFor="jobName">{state.filename}</output>
      </form>
      <div id="draftWarning" role="status">{state.draftWarning}</div>
      <p id="error" role="alert">{state.error}</p>
      <div id="skipped" role="status">{state.nightGoing || state.allGoing ? t("runAllGoing") : state.skipped}</div>
      <div id="versionHint" hidden={!state.versionHint}>{t("registeredRun")}</div>
      <Part wrap={inRed}><Cut /></Part>
      <Part wrap={inRed}><Held /></Part>
      {state.tab === "schedule" && (
        <Part wrap={inRed}><ScheduleTab /></Part>
      )}
      <div className="wrap card listed">
        <table id="jobs" role="table" aria-labelledby="pageTitle" className={[state.draftSaved ? "saved" : "", state.plan?.entries.some((e) => e.key !== "maintain") || state.known?.some((m) => m.job?.after?.length) ? "" : "noPlan"].filter(Boolean).join(" ") || undefined}>
          <colgroup>
            <col className="cState" /><col /><col className="cFlow" /><col className="cPlan" />
            <col className="cLast" /><col className="cHistory" /><col className="cActions" />
          </colgroup>
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">{t("status")}</th>
              <th scope="col" role="columnheader">{t("job")}</th>
              <th scope="col" role="columnheader" className="flowCell">{t("flowColumn")}</th>
              <th scope="col" role="columnheader" className="plan">{t("schedTitle")}</th>
              <th scope="col" role="columnheader">{t("lastRun")}</th>
              <th scope="col" role="columnheader" className="history-col">{t("lastSeven")}</th>
              <th scope="col" role="columnheader"><span className="sr">{t("actions")}</span></th>
            </tr>
          </thead>
          <Part wrap={sentence => <tbody role="rowgroup">{inRow(sentence)}</tbody>}><Rows /></Part>
        </table>
      </div>
      <p id="fileNote" role="status" hidden={!state.fileNote}>{state.fileNote}</p>
      <div id="tip" role="tooltip" hidden />
    </>
  );
}
