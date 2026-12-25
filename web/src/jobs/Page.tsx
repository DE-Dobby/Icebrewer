import { memo, type ReactNode } from "react";
import { composing, num } from "../core/values.ts";
import { t } from "../core/i18n.ts";
import { rdShort } from "../core/runDate.ts";
import { RunDateDialog } from "../ui/RunDateDialog.tsx";
import { inRed, Part } from "../ui/Part.tsx";
import { ago, changeText, draftTime, elapsed, exact, length, needsAttention, groups, progress, rowsText } from "./model.ts";
import type { Filter, Model, State } from "./model.ts";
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
});
const icons: Record<State, string> = {
  success: "✓", failed: "×", partial: "!", running: "▶",
  interrupted: "‖", waiting: "…", notrun: "", notsaved: "✎", differs: "≠",
};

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
  const live = r && m.state === "running" ? progress(r) : null;
  return (
    <>
      {m.href ? (
        <a className="title" data-f="title" href={m.href}>{m.name}</a>
      ) : (
        <span className="title">{m.name}</span>
      )}
      {short !== m.name && <span className="ident">{short}</span>}
      {m.state === "waiting" ? (
        line("state", t("waitOperation"))
      ) : live !== null ? (
        <span key="progress" className="sub line" data-tip={live}>{live}</span>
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
      {!!m.job?.next?.length && line("next", t("runsNext", { jobs: m.job.next.join(", ") }))}
    </>
  );
}

const shownTargets = (m: Model, open: boolean) =>
  m.targets.length > 3 && !open ? m.targets.slice(0, 3) : m.targets;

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
                ? t("countFrom", { time: ago(new Date(target.started), true) })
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
  if (!r) return t("notYet");
  const started = new Date(r.started),
    live = r.status === "running";
  const text = live ? t("lastNow") : ago(started);
  const time = live
    ? t("soFar", { time: length(elapsed(r)) })
    : r.duration == null
      ? ""
      : length(r.duration);
  return (
    <>
      <time tabIndex={0} data-f="time" dateTime={r.started} data-tip={exact(started)}>
        {text}
        <span className="sr">{", " + exact(started)}</span>
      </time>
      {r.run_date && <small>{t("rdName") + " " + rdShort(r.run_date)}</small>}
      <small className="duration">{time}</small>
    </>
  );
}

function HistoryCell({ m }: { m: Model }) {
  const base = m.kind === "file" ? "/?file=" + encodeURIComponent(m.file) : "/?job=" + encodeURIComponent(m.id);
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
        const text = [
          r.run_date ? t("rdName") + " " + r.run_date : "",
          words[r.status],
          exact(new Date(r.started)),
          r.status === "running" ? "" : length(r.duration),
        ]
          .filter(Boolean)
          .join(" · ");
        return (
          <a
            key={r.run_id}
            data-run={r.status}
            data-f={"run-" + r.run_id}
            tabIndex={i === m.history.length - 1 ? 0 : -1}
            href={base + "&run=" + encodeURIComponent(r.run_id)}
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
function ActionsCell({ m, menuOpen, busy }: { m: Model; menuOpen: boolean; busy: boolean }) {
  const attention = needsAttention(m.state),
    live = groups.running(m);
  let target: string | null = null,
    text = "",
    op: string | null = null;
  if (m.kind === "update") [op, text] = ["register", t("updateRegistration")];
  else if (m.kind === "draft") [target, text] = [m.href, t("continueDraft")];
  else if (live) [target, text] = [m.href, t("view")];
  else if (attention) [target, text] = [m.href + "&fix", t("fixStep")];
  else [op, text] = [m.kind === "file" ? "run-file" : "start", m.draft ? t("draftRunSaved") : t("run")];
  // A dated job which failed on one day must still be able to run another.
  const dated = !!(m.job?.run_date ?? m.info?.run_date) && (m.kind === "job" || m.kind === "file");
  if (dated && attention && !live)
    [op, text] = [m.kind === "file" ? "run-file" : "start", m.draft ? t("draftRunSaved") : t("run")];
  const linkText = dated && target && op ? t("fixStep") : text;
  const disabled = busy || live;
  const items: React.ReactNode[] = [];
  if (m.kind === "job" || m.kind === "file") {
    items.push(<a data-f="open" key="open" href={m.href!}>{t("openEditor")}</a>);
    if (m.history.length)
      items.push(
        <a data-f="history" key="history" href={m.href + "&run=" + encodeURIComponent(m.history.at(-1)!.run_id)}>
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
  if (dated && attention && !live && m.last?.run_date) item("restart", t("startOver"));
  if (m.kind === "file") item("register", t("registerOnly"));
  if (m.kind === "job") item("delete", t("remove"), { className: "remove", "data-id": m.id });
  return (
    <>
      <a
        className={"primary" + (target && attention && !live ? " fix" : "")}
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

const Row = memo(function Row(props: { m: Model; open: boolean; menuOpen: boolean; busy: boolean }) {
  const { m, open, menuOpen, busy } = props;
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
        <span className={"state result " + m.state}>
          <i aria-hidden="true">{icons[m.state]}</i>
          {labels()[m.state]}
        </span>
      </td>
      <th scope="row" role="rowheader" className="jobCell"><JobCell m={m} /></th>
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
      <td role="cell" className="actions"><ActionsCell m={m} menuOpen={menuOpen} busy={busy} /></td>
    </tr>
  );
});

function Empty() {
  const { empty, exampleBusy } = page.store.use();
  return (
    <tr className="empty" role="row">
      <td role="cell" colSpan={7}>
        {empty === "noMatch" ? (
          <p>{t("noMatchJob")}</p>
        ) : (
          <>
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
          </>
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

function Rows() {
  const { rows, unfolded, menuKey, busy, empty } = page.store.use();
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
      {rows.map(m => (
        <Part key={m.key} resetKey={m} wrap={inRow}>
          <Row m={m} open={unfolded.has(m.key)} menuOpen={menuKey === m.key} busy={busy} />
        </Part>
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

export function Page() {
  const state = page.store.use();
  return (
    <>
      <div className="heading" data-bar="page">
        <h1 id="pageTitle">{t("jobs")}</h1>
        <div id="count" role="group" aria-label={t("filterLabel")}>
          {filters().map(([name, label, id]) => (
            <button
              type="button"
              key={name}
              id={id}
              data-filter={name}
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
        <button
          id="newJob"
          aria-label={t("newJob")}
          aria-controls="create"
          aria-expanded={state.createOpen}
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
        <button id="submitJob" disabled={!state.openable}>{t("openJob")}</button>
        <output id="filename" htmlFor="jobName">{state.filename}</output>
      </form>
      <div id="draftWarning" role="status">{state.draftWarning}</div>
      <p id="error" role="alert">{state.error}</p>
      <div id="skipped" role="status">{state.skipped}</div>
      <div id="versionHint" hidden={!state.versionHint}>{t("registeredRun")}</div>
      <div className="wrap">
        <table id="jobs" role="table" aria-labelledby="pageTitle" className={state.draftSaved ? "saved" : undefined}>
          <colgroup>
            <col className="cState" /><col /><col className="cTables" /><col className="cRows" />
            <col className="cLast" /><col className="cHistory" /><col className="cActions" />
          </colgroup>
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">{t("status")}</th>
              <th scope="col" role="columnheader">{t("job")}</th>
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
      <Part wrap={inRed}><RunDateDialog /></Part>
    </>
  );
}
