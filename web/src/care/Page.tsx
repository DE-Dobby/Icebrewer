import type { ReactNode } from "react";
import { lang, t } from "../core/i18n.ts";
import { can, mayOpen, useMe } from "../core/can.ts";
import { num } from "../core/values.ts";
import { clock, monthDay, PARTS, since, size, worth } from "./model.ts";
import type { Detail, Job, Made, Part, Preview, Refusal, Row } from "./model.ts";
import { Shape } from "../ui/Shape.tsx";
import { Trace } from "./Trace.tsx";
import { RunDateDialog } from "../ui/RunDateDialog.tsx";
import { RangeDialog } from "../ui/RangeViews.tsx";
import { Back, Checks, Data, Flow, Header, Snapshots, Tree, trouble } from "./View.tsx";
import { day } from "../jobs/model.ts";
import * as page from "./state.ts";

type Key = Parameters<typeof t>[0];

// The sentences the server names by key. Only those named in a script are sent.
const refusals: Record<string, Key> = {
  careBusy: "careBusy",
  careBusyUnnamed: "careBusyUnnamed",
  careTaken: "careTaken",
  careForeign: "careForeign",
  careRest: "careRest",
  careShared: "careShared",
  careOutside: "careOutside",
  careStorage: "careStorage",
  careUnreadable: "careUnreadable",
  careOtherUnread: "careOtherUnread",
  careMissing: "careMissing",
  careMoved: "careMoved",
  careRows: "careRows",
  careNoTable: "careNoTable",
};

const fill = (text: string, values: Record<string, string>) =>
  text.replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);

const say = (refusal: Refusal) => fill(t(refusals[refusal.key] ?? "careTaken"), refusal.values);
const words = (key: Key, values: Record<string, string>) => fill(t(key), values);
const count = (n: number) => words("careCount", { n: num(n) });
const bytes = (n: number | null | undefined) => size(n, lang());
const number = (n: number | null | undefined) => (n == null ? "–" : num(n));

const names: Record<Part, Key> = { expire: "careExpire", compact: "careCompact", orphans: "careOrphans" };
const buttons: Record<Part, Key> = { expire: "careRemove", compact: "careMerge", orphans: "careRemove" };

function Dot({ kind, children }: { kind: string; children: ReactNode }) {
  return (
    <span className={"mark " + kind}>
      <i aria-hidden="true" />
      {children}
    </span>
  );
}

const states: Record<Row["status"], Key> = {
  need: "careNeeds",
  ok: "careFine",
  skip: "careSkip",
  running: "careRunning",
};

function Worth({ row }: { row: Row }) {
  if (row.error) return <span className="quiet">{row.error}</span>;
  if (row.refused) return <span className="quiet">{say(row.refused)}</span>;
  if (row.status !== "need") return <>–</>;
  return (
    <span className="warn">
      {(row.freeable ?? 0) >= 100 * 1024 * 1024 ? words("careFreeable", { size: bytes(row.freeable) }) : t("careMergeWorth")}
    </span>
  );
}

type Listed = Row & { load: string | null; job: string | null; good: string | null };

/** Failed and held loads first, then stopped ones, then by name. */
const urgency = (status: string | null) => (status === "failed" ? 0 : status === "held" ? 1 : status === "stopped" ? 2 : 3);

const unloaded = (row: Listed) => row.load === "failed" || row.load === "held";

function LoadState({ row }: { row: Listed }) {
  const wrong = trouble(row.load);
  if (wrong) return <Dot kind={row.load!}>{t(wrong[1])}</Dot>;
  if (row.load === "running") return <Dot kind="running">{t("running")}</Dot>;
  if (row.load === "not_run") return <Dot kind="skip">{t("not_run")}</Dot>;
  return row.load ? <Dot kind="ok">{t("careFine")}</Dot> : <span className="quiet">–</span>;
}

const when = (iso: string) => {
  const at = new Date(iso);
  return day(at) + " " + at.toLocaleTimeString(lang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
};

function Tables() {
  const { rows, filter, mode, tree, search } = page.store.use();
  const all: Listed[] | undefined = rows?.map(r => {
    const found = tree?.tables.find(x => x.table === r.table);
    return { ...r, load: found?.status ?? null, job: found?.job ?? null, good: found?.good ?? null };
  });
  const tidy = mode === "tidy";
  const wanted = (r: Listed) => (tidy ? r.status === "need" : unloaded(r));
  const needing = all?.filter(wanted).length ?? 0;
  const text = search.trim().toLowerCase();
  const shown = (all ?? [])
    .filter(r => (filter === "all" || wanted(r)) && (r.table + " " + (r.job ?? "")).toLowerCase().includes(text))
    .sort((a, b) => (tidy ? 0 : urgency(a.load) - urgency(b.load) || a.table.localeCompare(b.table)));
  const columns = tidy ? 8 : 6;
  const open = (row: Listed) => (
    <td className="actions">
      <a className="primary" href={page.tableHref(row.table, tidy ? "care" : "data")} aria-label={t("careOpen") + " " + row.table}>
        {t("careOpen")}
      </a>
    </td>
  );
  return (
    <>
      <div className="heading" data-bar="page">
        <h1 id="pageTitle">{t("railTables")}</h1>
        <div id="mode" className="filters" role="group" aria-label={t("tablesView")}>
          <button type="button" aria-pressed={!tidy} onClick={() => page.chooseMode("loads")}>{t("tablesLoads")}</button>
          <button type="button" aria-pressed={tidy} onClick={() => page.chooseMode("tidy")}>{t("tablesCare")}</button>
        </div>
        {all && (
          <div id="count" className="filters" role="group" aria-label={t("careState")}>
            <button type="button" aria-pressed={filter === "all"} onClick={() => page.choose("all")}>
              {t("careAll")}
              <b>{num(all.length)}</b>
            </button>
            <button type="button" id="attention" className="attention" hidden={!needing && filter === "all"} aria-pressed={filter === "need"} onClick={() => page.choose("need")}>
              {t(tidy ? "careNeeds" : "tablesFailedLoads")}
              <b>{num(needing)}</b>
            </button>
          </div>
        )}
        <span className="sp" />
        <input type="search" id="tableSearch" aria-label={t("tablesFind")} placeholder={t("tablesFind")} value={search} onChange={e => page.search(e.currentTarget.value)} />
      </div>
      <Failure />
      <div className="listWrap card">
        <table className={"tableList " + mode}>
          {tidy ? (
            <colgroup>
              <col className="cState" /><col className="cName" /><col className="cSize" /><col className="cSnapshots" />
              <col className="cFiles" /><col className="cWorth" /><col className="cLast" /><col className="cOpen" />
            </colgroup>
          ) : (
            <colgroup>
              <col className="cState" /><col className="cName" /><col className="cJob" /><col className="cRows" /><col className="cGood" /><col className="cOpen" />
            </colgroup>
          )}
          <thead>
            <tr>
              <th>{t("careState")}</th><th>{t("careTableCol")}</th>
              {tidy ? (
                <>
                  <th className="num">{t("careSize")}</th><th className="num">{t("careSnapshots")}</th><th>{t("careFiles")}</th>
                  <th>{t("careWorth")}</th><th>{t("careLast")}</th>
                </>
              ) : (
                <><th>{t("tablesJob")}</th><th className="num">{t("tableRowsColumn")}</th><th>{t("tablesLastGood")}</th></>
              )}
              <th><span className="sr">{t("careOpen")}</span></th>
            </tr>
          </thead>
          <tbody id="items">
            {shown.map(row => (
              <tr key={row.table} data-table={row.table} data-state={tidy ? row.status : row.load ?? "none"}>
                <td>{tidy ? <Dot kind={row.status}>{t(states[row.status])}</Dot> : <LoadState row={row} />}</td>
                <th scope="row"><a className="title" href={page.tableHref(row.table, tidy ? "care" : "data")}>{row.table}</a></th>
                {tidy ? (
                  <>
                    <td className="num">{bytes(row.size)}</td>
                    <td className="num">{row.published == null ? "–" : count(row.published)}</td>
                    <td className="files">
                      {row.files == null ? "–" : row.small == null ? count(row.files) : words("careFilesSmall", { files: num(row.files), small: num(row.small) })}
                    </td>
                    <td><Worth row={row} /></td>
                    <td>{row.last ? since(new Date(row.last), lang()) : row.status === "skip" ? "–" : t("careNever")}</td>
                  </>
                ) : (
                  <>
                    <td className="job">{row.job ?? <span className="quiet">–</span>}</td>
                    <td className="num">{number(row.rows)}</td>
                    <td>{row.good ? when(row.good) : <span className="quiet">–</span>}</td>
                  </>
                )}
                {open(row)}
              </tr>
            ))}
            {!shown.length && (
              <tr className="empty">
                <td colSpan={columns}>
                  {all && !all.length ? (
                    <div className="blank">
                      <div className="shapes" aria-hidden="true">
                        <Shape kind="file" off /><i /><Shape kind="filt" off /><i /><Shape kind="load" off />
                      </div>
                      <p>{t("careEmpty")}</p>
                      <p>{t("tablesNoneNote")}</p>
                      {mayOpen("/jobs") && <div className="actions"><a className="bt p" href="/jobs">{t("historyToJobs")}</a></div>}
                    </div>
                  ) : all ? (
                    <p className="inside">{t("tablesNoMatch")}</p>
                  ) : (
                    t("careLoading")
                  )}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Failure() {
  const { error } = page.store.use();
  return <div id="error" role="alert">{error}</div>;
}

const summary = (p: Preview) =>
  p.files == null || p.small == null
    ? [bytes(p.size), t("careSnapshots") + " " + count(p.snapshots)].join(" · ")
    : words("careHead", { size: bytes(p.size), snapshots: num(p.snapshots), files: num(p.files), small: num(p.small) });

/** What the preview column says of one action. */
function will(part: Part, p: Preview): string {
  const planned = p[part];
  if (planned.refused) return say(planned.refused);
  if (part === "expire")
    return planned.count
      ? words("careExpireWill", { days: num(p.days), count: count(planned.count), size: bytes(planned.bytes) })
      : t("careExpireNone");
  if (part === "compact")
    return planned.count ? words("careCompactWill", { count: num(planned.count), into: num(planned.into) }) : t("careCompactNone");
  return planned.count ? words("careOrphanWill", { count: num(planned.count), size: bytes(planned.bytes) }) : t("careOrphanNone");
}

function caution(part: Part, p: Preview): ReactNode {
  const planned = p[part];
  if (!worth(planned)) return null;
  if (part === "expire")
    return planned.since ? <span className="warn">{words("careExpireNote", { date: monthDay(planned.since, lang()) })}</span> : null;
  return (
    <span className="quiet">
      {part === "compact" ? words("careCompactNote", { days: num(p.days) }) : words("careOrphanNote", { days: num(3) })}
    </span>
  );
}

function made(item: Made): string {
  if (item.refused) return say(item.refused);
  if (item.error) return words("careFailed", { why: item.error });
  const n = item.count ?? 0;
  if (item.part === "expire") return n ? words("careExpired", { count: count(n) }) : t("careExpireNone");
  if (item.part === "compact")
    return n ? words("careMerged", { count: num(n), into: num(item.into) }) : t("careCompactNone");
  return n ? words("careRemoved", { count: num(n) }) : t("careOrphanNone");
}

function Step({ part, index, preview, job, jobs, starting }: { part: Part; index: number; preview: Preview; job: Job | null; jobs: string[]; starting: boolean }) {
  const planned = preview[part];
  const stepN = words("careStepN", { n: num(index + 1) });
  let state: ReactNode = <Dot kind="todo">{stepN}</Dot>;
  let text = will(part, preview);
  let note: ReactNode = caution(part, preview);
  let action: ReactNode = worth(planned) && can("care_start") ? (
    <button type="button" className="primary" data-act={part} disabled={starting || !!job} onClick={() => page.act([part])}>
      {t(buttons[part])}
    </button>
  ) : null;
  if (job?.parts.includes(part)) {
    const done = job.done.find(d => d.part === part);
    action = null;
    note = null;
    if (done) {
      state = <Dot kind={done.refused || done.error ? "skip" : "ok"}>{t("careDone")}</Dot>;
      text = made(done);
    } else if (job.part === part) {
      state = <Dot kind="running">{t(part === "compact" ? "careMerging" : "careRemoving")}</Dot>;
      const at = job.progress;
      if (at?.total && part !== "expire")
        text = words(part === "compact" ? "careMergedN" : "careRemovedN", { done: num(at.done), total: num(at.total) });
      note = <span className="quiet">{jobs.length ? words("careJobWaits", { jobs: jobs.join(", ") }) : t("careJobsWait")}</span>;
      action = can("care_stop") && (
        <button type="button" data-act="stop" onClick={page.stop}>
          {t("careStop")}
        </button>
      );
    } else {
      state = <Dot kind="todo">{t("careQueued")}</Dot>;
      const before = job.parts[job.parts.indexOf(part) - 1];
      if (before) text = t(before === "expire" ? "careAfterExpire" : "careAfterCompact");
    }
  }
  return (
    <tr data-part={part} className={job?.part === part ? "now" : ""}>
      <td>{state}</td>
      <th scope="row"><span className="title">{t(names[part])}</span></th>
      <td>{text}</td>
      <td>{note}</td>
      <td className="actions">{action}</td>
    </tr>
  );
}

function Result({ job }: { job: Job }) {
  const { before, after } = job.result!;
  const lines: [Key, string, string][] = [
    ["careSize", bytes(before.size), bytes(after.size)],
    ["careSnapshots", count(before.snapshots), count(after.snapshots)],
    ["careLive", before.files == null ? "–" : count(before.files), after.files == null ? "–" : count(after.files)],
  ];
  return (
    <>
      <p className="quiet" id="outcome" role="status">
        {words("careFinished", { rows: number(after.rows) })}
      </p>
      {job.done.filter(d => d.refused).map(d => <p className="warn" key={d.part}>{t(names[d.part])}: {say(d.refused!)}</p>)}
      <table className="compare">
        <colgroup><col className="cItem" /><col className="cValue" /><col className="cValue" /><col /></colgroup>
        <thead>
          <tr><th>{t("careItem")}</th><th>{t("careBefore")}</th><th>{t("careAfter")}</th><th /></tr>
        </thead>
        <tbody>
          {lines.map(([key, a, b]) => (
            <tr key={key}>
              <th scope="row"><span className="title">{t(key)}</span></th>
              <td>{a}</td>
              <td><b>{b}</b></td>
              <td />
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function historyText(item: Detail["history"][number]): string {
  if (item.status === "failed") return item.refused ? say(item.refused) : words("careFailed", { why: item.error ?? "" });
  if (item.action === "compact") return words("careHistCompact", { count: num(item.count), into: num(item.into) });
  return words("careHistExpire", { count: num(item.count), size: bytes(item.bytes) });
}

function Past({ detail }: { detail: Detail }) {
  return (
    <section>
      <h2>{t("careHistory")}</h2>
      {detail.history.length ? (
        <table className="past">
          <colgroup><col className="cTime" /><col className="cDid" /><col /></colgroup>
          <thead>
            <tr><th>{t("careTime")}</th><th>{t("careDid")}</th><th>{t("careResult")}</th></tr>
          </thead>
          <tbody>
            {detail.history.map((item, i) => (
              <tr key={i}>
                <td>{clock(item.time, lang())}</td>
                <td>{t(names[item.action])}</td>
                <td className={item.status === "failed" ? "warn" : ""}>{historyText(item)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="quiet">{t("careNoHistory")}</p>
      )}
    </section>
  );
}

/** What care sees of the table and what it may do. */
function Care() {
  const { detail, preview, seen, lost, starting } = page.store.use();
  const job = detail?.job ?? null;
  const running = job?.state === "running";
  // How the action which this tab followed has ended.
  const ended = job && !running && job.id === seen ? job : null;
  const result = ended?.state === "done" && ended.result;
  const all = preview && !preview.refused ? PARTS.filter(p => worth(preview[p])) : [];
  const notice = ended?.refused
    ? say(ended.refused)
    : ended?.state === "stopped"
      ? t("careStopped")
      : ended?.state === "failed"
        ? ended.done.map(d => (d.refused || d.error ? made(d) : "")).filter(Boolean).join(" ") || words("careFailed", { why: ended.error ?? "" })
        : lost
          ? t("careLost")
          : detail?.taken
            ? t("careTakenHere")
            : "";
  const steps = preview && (
    <tbody id="items">
      {PARTS.map((part, i) => (
        <Step key={part} part={part} index={i} preview={preview} job={running ? job : null} jobs={detail?.writers ?? []} starting={starting || !!detail?.taken} />
      ))}
    </tbody>
  );
  return (
    <section className="care" aria-labelledby="careTitle">
      <div className="cardHead">
        <h2 id="careTitle">{t("tablesCare")}</h2>
        {preview && !preview.refused && !result && <span className="quiet" id="summary">{summary(preview)}</span>}
        <span className="sp" />
        {detail && !detail.missing && !result && !running && !detail.taken && preview && !preview.refused && can("care_start") && (
          <button type="button" id="allAtOnce" className="bt p" disabled={starting || !all.length} onClick={() => page.act([...PARTS])}>
            {t("careAllAtOnce")}
          </button>
        )}
        {result && (
          <button type="button" id="again" className="bt" onClick={page.dismiss}>
            {t("careAgain")}
          </button>
        )}
      </div>
      {detail?.missing ? (
        <p className="inside">{t("careGone")}</p>
      ) : !detail ? (
        <p className="inside quiet">{t("careLoading")}</p>
      ) : result ? (
        <Result job={ended!} />
      ) : (
        <>
          <p className="warn inside" id="notice" role="status">{notice}</p>
          {preview?.refused ? (
            <p className="inside" id="refused">{say(preview.refused)}</p>
          ) : preview ? (
            <div className="wrap card">
              <table className="steps">
                <colgroup><col className="cState" /><col className="cAction" /><col className="cPreview" /><col /><col className="cOpen" /></colgroup>
                <thead>
                  <tr>
                    <th>{t("careStepCol")}</th><th>{t("careActionCol")}</th><th>{t("carePreviewCol")}</th>
                    <th>{t("careCaution")}</th><th />
                  </tr>
                </thead>
                {steps}
              </table>
            </div>
          ) : (
            <p className="inside quiet">{t("careLoading")}</p>
          )}
        </>
      )}
      {detail && !detail.missing && !running && <Past detail={detail} />}
    </section>
  );
}

function Table() {
  const { view, detail } = page.store.use();
  const gone = view?.missing || detail?.missing;
  // The trace of a column reads the job which loads the table.
  const tab = page.tab === "trace" && !can("table_lineage") ? "data" : page.tab;
  return (
    <>
      <Header />
      <Failure />
      <Back />
      {gone ? (
        <p>{t("careGone")}</p>
      ) : tab === "care" ? (
        <Care />
      ) : tab === "snapshots" ? (
        <Snapshots />
      ) : tab === "trace" ? (
        <Trace />
      ) : tab === "checks" ? (
        <Checks />
      ) : (
        <div className="overview">
          <Data />
          <Flow />
        </div>
      )}
    </>
  );
}

export function Page() {
  useMe();
  return (
    <div className={"tablesLayout" + (page.table === null ? " list" : "")}>
      <RunDateDialog />
      <RangeDialog />
      {page.table !== null && <Tree />}
      <div className="pane">{page.table === null ? <Tables /> : <Table />}</div>
    </div>
  );
}
