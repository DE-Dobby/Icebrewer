import { Fragment, memo, type ReactNode } from "react";
import { composing, num } from "../core/values.ts";
import { t } from "../core/i18n.ts";
import { rdShort } from "../core/runDate.ts";
import { dayText, waitText } from "../ui/range.ts";
import { inRed, Part } from "../ui/Part.tsx";
import { Shape } from "../ui/Shape.tsx";
import { ago, changeText, day, draftTime, elapsed, exact, length, needsAttention, groups, holding, part, runHref, progress, stepCount, rowsText, section } from "./model.ts";
import type { Filter, Model, Section, State } from "./model.ts";
import * as page from "./state.ts";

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
});
/** The badge of each state, as on the history page. A job which runs has the
 * bear and orange words instead. */
const badges: Record<State, string> = {
  success: " chip result g", failed: " chip result r", partial: " chip result r", interrupted: " chip result r",
  waiting: " chip result o", retrying: " chip result o", running: "", not_run: " chip result dashed",
  notrun: " chip result dashed", differs: " chip result dashed", notsaved: " chip result unsaved",
} as Record<State, string>;

function JobCell({ m }: { m: Model }) {
  // The same words before and after the first run: the file name without .yaml.
  // A file name that cannot be a job ID gets a made-up one, which nobody should have to read.
  const registered = m.kind === "job" || m.kind === "file";
  const made = registered && m.file && /^job_[0-9a-f]{16}$/.test(m.id);
  const draft = m.draft as { saved_at: string; path?: string | null };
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
      {!!m.job?.version && <span className="chip ver">v{m.job.version}</span>}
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
      ) : needsAttention(m.state) ? (
        line(
          "state",
          m.job!.failure_reason || (m.state === "interrupted" ? t("interruptedReason") : t("listReasonStepFailed")),
          "bad",
        )
      ) : null}
      {!!r?.needs_reconciliation?.length &&
        m.kind !== "update" &&
        line("reconcile", t("reconcileTables", { tables: r.needs_reconciliation.join(", ") }), "bad")}
      {m.kind === "update" && line("update", t("differentJob", { job: m.info!.update }))}
      {m.kind === "draft"
        ? line("draft", t("draftSavedAt", { time: draftTime(draft) }), "draftMark")
        : m.draft && line("draft", t("draftLabel") + " · " + draftTime(draft), "draftMark")}
      {m.job?.changed && line("changed", t("changed"), "note")}
      {!!m.job?.next?.length && line("next", t("runsNext", { jobs: m.job.next.map(id => page.store.get().rows.find(x => x.job?.id === id)?.name ?? id).join(", ") }))}
      {m.job?.range && (
        <button type="button" className="rangeLink" data-op="range" data-f="range">
          {t("rgShow", { first: dayText(m.job.range.first, m.job.range.last), last: dayText(m.job.range.last, m.job.range.first) })}
        </button>
      )}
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

function RowsCell({ m, open }: { m: Model; open: boolean }) {
  const r = m.last;
  const targets = shownTargets(m, open);
  const loaded =
    m.kind !== "update" &&
    r &&
    (r.tables_total! > 1 || r.tables_loaded! > 0) &&
    (r.status === "partial" || r.status === "running" || r.tables_loaded! < r.tables_total!) &&
    r.status !== "success";
  return (
    <>
      {targets.map((target, i) => {
        const count = target.rows == null ? "–" : rowsText(target.rows);
        // A change belongs to the run that made it. Otherwise say how old the count is.
        const change =
          target.rows == null
            ? ""
            : target.run_id === r?.run_id
              ? changeText(target)
              : target.started
                ? needsAttention(m.state)
                  ? t("keptFrom", { time: day(new Date(target.started)) })
                  : t("countFrom", { time: ago(new Date(target.started), true) })
                : "";
        return (
          <div className="pair" key={i}>
            <span className="tname">{target.table}</span>
            <span>{count}</span>
            {change && <small>{change}</small>}
          </div>
        );
      })}
      {!targets.length && "–"}
      {loaded && (
        <small className="loaded">
          {t("loadedSummary", { loaded: num(r.tables_loaded), total: num(r.tables_total) })}
        </small>
      )}
      <Fold m={m} open={open} />
    </>
  );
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
          waits ? t("rtState") : words[r.status],
          exact(new Date(r.started)),
          r.status === "running" || r.status === "not_run" ? "" : length(r.duration),
        ]
          .filter(Boolean)
          .join(" · ");
        return (
          <a
            key={r.run_id}
            data-run={waits ? "retrying" : r.status}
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
      {e && m.state === "running" && e.stopping && <span role="status">{t("lineStopping")}</span>}
      {e && m.state === "running" && e.stoppable && !e.stopping && (e.night
        ? button("stop", t("lineStopNight"), t("lineStopNightOf", { job: m.name }), true)
        : button("stop", t("lineStop"), t("lineStopOf", { job: m.name })))}
      {e && m.state === "waiting" && e.place !== 1 && button("first", t("lineFirst"), t("lineFirstOf", { job: m.name }))}
      {e && m.state === "waiting" && button("cancel", t("connCancel"), t("lineCancelOf", { job: m.name }))}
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
  const attention = needsAttention(m.state);
  let target: string | null = null,
    text = "",
    op: string | null = null;
  if (m.kind === "update") [op, text] = ["register", t("updateRegistration")];
  else if (m.kind === "draft") [target, text] = [m.href, t("continueDraft")];
  // A held job has nothing to fix of its own.
  else if (attention && m.state !== "not_run") [target, text] = [m.href + "&fix", t("fixStep")];
  else [op, text] = [m.kind === "file" ? "run-file" : "start", m.draft ? t("draftRunSaved") : t("run")];
  // A dated job which failed on one day must still be able to run another.
  const dated = !!(m.job?.run_date ?? m.info?.run_date) && (m.kind === "job" || m.kind === "file");
  if (dated && attention)
    [op, text] = [m.kind === "file" ? "run-file" : "start", m.draft ? t("draftRunSaved") : t("run")];
  const linkText = dated && target && op ? t("fixStep") : text;
  const disabled = busy;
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
      <button type="button" data-op={name} data-f={name} key={name} disabled={disabled} {...props}>
        {label}
      </button>,
    );
  if (dated && attention && m.last?.run_date) item("restart", t("startOver"));
  if (m.kind === "file") item("register", t("registerOnly"));
  if (m.kind === "job") item("delete", t("remove"), { className: "remove", "data-id": m.id });
  return (
    <>
      <a
        className={"primary" + (target && attention ? " fix" : "")}
        hidden={!target}
        href={target ?? undefined}
        aria-label={target ? linkText + " · " + m.name : undefined}
      >
        {target ? linkText : null}
      </a>
      <button
        type="button"
        className={"run" + (m.draft ? " saved" : "")}
        hidden={!op}
        data-op={op ?? undefined}
        data-id={op ? m.id : undefined}
        aria-label={op ? text + " · " + m.name : undefined}
        disabled={!!op && disabled}
      >
        {op ? text : null}
      </button>{" "}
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

const Row = memo(function Row(props: { m: Model; open: boolean; menuOpen: boolean; busy: boolean; leaving: boolean }) {
  const { m, open, menuOpen, busy, leaving } = props;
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
      <th scope="row" role="rowheader" className="jobCell"><JobCell m={m} /></th>
      <td role="cell" className="flowCell"><FlowCell m={m} /></td>
      <td role="cell" className="tables">
        {m.targets.length ? (
          <>
            {shownTargets(m, open).map((target, i) => <div className="pair" key={i}>{target.table}</div>)}
            <Fold m={m} open={open} />
          </>
        ) : (
          "–"
        )}
      </td>
      <td role="cell" className="rows num"><RowsCell m={m} open={open} /></td>
      <td role="cell" className="last"><LastCell m={m} /></td>
      <td role="cell" className="history-col"><HistoryCell m={m} /></td>
      <td role="cell" className="actions"><ActionsCell m={m} menuOpen={menuOpen} busy={busy} leaving={leaving} /></td>
    </tr>
  );
});

function Empty() {
  const { empty, exampleBusy } = page.store.use();
  return (
    <tr className="empty" role="row">
      <td role="cell" colSpan={8}>
        {empty === "noMatch" ? (
          <p>{t("noMatchJob")}</p>
        ) : (
          <div className="blank">
            <div className="shapes" aria-hidden="true">
              <Shape kind="file" /><i /><Shape kind="filt" /><i /><Shape kind="load" />
            </div>
            <p>{t("noJobs")}</p>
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
          </div>
        )}
      </td>
    </tr>
  );
}

const inRow = (sentence: ReactNode) => (
  <tr role="row">
    <td role="cell" colSpan={8}>{inRed(sentence)}</td>
  </tr>
);

/** The other columns, each hidden where the page has no room for it. */
const Blank = () => ["flowCell", "tables", "rows", "last", "history-col", "actions"].map(name => <td className={name + " spacer"} aria-hidden="true" key={name} />);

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
  const { rows, unfolded, menuKey, busy, leaving, empty, room } = page.store.use();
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
              <Row m={m} open={unfolded.has(m.key)} menuOpen={menuKey === m.key} busy={busy.has(m.key)}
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
  const { rows, filter, resuming, night, allGoing } = page.store.use();
  const found = filter === "all" ? holding(rows) : null;
  if (!found) return null;
  const { m, count } = found;
  return (
    <div id="held" role="status">
      <b>{t("heldBanner", { job: m.name, count: num(count) })}</b>
      <span>{m.job?.failure_reason}</span>
      <span className="sp" />
      <a className="bt" href={m.href + "&fix"}>{t("fixStep")}</a>
      <button type="button" className="bt p" disabled={night || allGoing || resuming === m.last!.run_id} onClick={() => page.resume(m)}>
        {resuming === m.last!.run_id ? t("running") : t("resumeJob")}
      </button>
    </div>
  );
}

export function Page() {
  const state = page.store.use();
  return (
    <>
      <div className="heading" data-bar="page">
        <h1 id="pageTitle">{t("jobs")}</h1>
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
        <button type="button" id="runAll" className="bt" hidden={state.rows.length < 2 && !state.several} disabled={state.night || state.allGoing} onClick={page.runAll}>
          {"▷ " + t("runAll")}
        </button>
        <button
          id="newJob"
          aria-label={t("newJob")}
          aria-controls="create"
          aria-expanded={state.createOpen}
          className="bt"
          onClick={page.toggleCreate}
        >
          {"+ " + t("newJob")}
        </button>
      </div>
      <form
        id="create"
        hidden={!state.createOpen}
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
      <Part wrap={inRed}><Held /></Part>
      <div className="wrap card">
        <table id="jobs" role="table" aria-labelledby="pageTitle" className={state.draftSaved ? "saved" : undefined}>
          <colgroup>
            <col className="cState" /><col /><col className="cFlow" /><col className="cTables" /><col className="cRows" />
            <col className="cLast" /><col className="cHistory" /><col className="cActions" />
          </colgroup>
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">{t("status")}</th>
              <th scope="col" role="columnheader">{t("job")}</th>
              <th scope="col" role="columnheader" className="flowCell">{t("flowColumn")}</th>
              <th scope="col" role="columnheader" className="tables">{t("targetTables")}</th>
              <th scope="col" role="columnheader" className="num">{t("tableRowsColumn")}</th>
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
