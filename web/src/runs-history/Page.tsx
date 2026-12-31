// The run history: seven days, and the runs of one of them.
import { type MouseEvent, type ReactNode } from "react";
import { lang, t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { length } from "../jobs/model.ts";
import { Shape } from "../ui/Shape.tsx";
import { addDays, clockOf, dayKey, happened, monthDayOf, weekOf, type Run } from "./model.ts";
import { Chip, RunView } from "./Run.tsx";
import * as page from "./state.ts";

/** A link which shows its target without loading the page anew. */
export function follow(to: Parameters<typeof page.go>[0]) {
  const q = new URLSearchParams(Object.entries(to).filter(([, v]) => v) as [string, string][]);
  return {
    href: "/history" + (String(q) && "?" + q),
    onClick: (e: MouseEvent) => {
      if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      page.go(to);
    },
  };
}

function Days() {
  const { week, today } = page.store.use();
  const { job } = page.address();
  const { days, at } = weekOf(page.chosen(today), today);
  const show = (day: Date) => page.go({ job, day: dayKey(day) });
  const month = days[6].toLocaleDateString(lang(), { year: "numeric", month: "long" });
  const older = !!week?.first && new Date(week.first) < days[0];
  const newer = dayKey(days[6]) !== dayKey(today);
  return (
    <>
      <div className="monthRow">
        <h2>{month}</h2>
        <button type="button" className="bt" id="earlier" aria-label={t("historyEarlier")} disabled={!older} onClick={() => show(addDays(days[at], -7))}>‹</button>
        <button type="button" className="bt" id="later" aria-label={t("historyLater")} disabled={!newer} onClick={() => show(addDays(days[at], 7))}>›</button>
      </div>
      <div className="days" role="group" aria-label={t("historyDays")}>
        {days.map((day, i) => {
          const found = week?.days[i];
          const now = dayKey(day) === dayKey(today);
          return (
            <button type="button" key={dayKey(day)} data-day={dayKey(day)} aria-pressed={i === at} onClick={() => show(day)}>
              <span><b>{day.getDate()}</b> {now ? t("rdToday") : day.toLocaleDateString(lang(), { weekday: "short" })}</span>
              <span className="counts">
                <span>{found ? t("historyRuns", { count: num(found.total) }) : ""}</span>
                {found?.attention ? <em className="bad">{t("historyCheck", { count: num(found.attention) })}</em>
                  : found?.total ? <em className="good">{t("historyAllGood")}</em> : null}
              </span>
            </button>
          );
        })}
      </div>
    </>
  );
}

function Row({ run }: { run: Run }) {
  const { job } = page.address();
  const to = follow({ job: run.job, run: run.run_id });
  return (
    <tr data-run={run.run_id} data-job={run.job} data-status={run.status}>
      <td>{clockOf(run.started)}</td>
      <th scope="row">
        <a {...to} aria-label={run.name + " · " + clockOf(run.started)}>{run.name}</a>
        {job || run.name === run.job ? null : <small>{run.job}</small>}
        {run.run_date ? <small className="runDate">{t("rdName")} {run.run_date}</small> : null}
      </th>
      <td><Chip status={run.stopped ? "stopped" : run.status} waits={!!run.retry} /></td>
      <td className={"what" + (run.status === "held" ? " held" : run.status !== "not_run" && run.reason ? " stopped" : "")}>
        <span title={happened(run)}>{happened(run)}</span>
      </td>
      <td className="num">{run.status === "not_run" ? "–" : length(run.duration)}</td>
      <td className="chevron" aria-hidden="true">›</td>
    </tr>
  );
}

export function Blank({ title, note, children }: { title: string; note?: string; children?: ReactNode }) {
  return (
    <div className="blank">
      <div className="shapes" aria-hidden="true">
        <Shape kind="file" off /><i /><Shape kind="filt" off /><i /><Shape kind="load" off />
      </div>
      <h2>{title}</h2>
      {note ? <p>{note}</p> : null}
      {children ? <div className="actions">{children}</div> : null}
    </div>
  );
}

function Runs() {
  const { week, today, only } = page.store.use();
  const { days, at } = weekOf(page.chosen(today), today);
  if (!week) return page.store.get().error ? null : <p className="quiet">{t("careLoading")}</p>;
  if (!week.any)
    return (
      <div className="card">
        <Blank title={t("historyNone")} note={t("historyNoneNote")}>
          <a className="bt p" href="/jobs">{t("historyToJobs")}</a>
        </Blank>
      </div>
    );
  const day = week.days[at];
  const chips: [typeof only, string, number, string][] = [
    [null, t("filterAll"), day.total, ""],
    ["attention", t("filterAttention"), day.attention, "attention"],
    ["success", t("success"), week.runs.filter(r => r.status === "success").length, "good"],
  ];
  return (
    <>
      <div className="dayRow">
        <h2 id="dayTitle">{monthDayOf(days[at])}</h2>
        <div className="filters" role="group" aria-label={t("filterLabel")}>
          {chips.map(([name, label, count, kind]) => (
            <button type="button" key={label} className={kind} data-only={name ?? "all"} aria-pressed={only === name}
              hidden={name !== null && !count && only !== name} onClick={() => page.choose(name)}>
              {label}
              {name === "success" && only !== null && only !== "success" ? null : <b>{num(count)}</b>}
            </button>
          ))}
        </div>
      </div>
      {week.runs.length ? (
        <div className="card">
          <table id="runs" aria-labelledby="dayTitle">
            <colgroup><col className="cStart" /><col className="cJob" /><col className="cResult" /><col /><col className="cTime" /><col className="cOpen" /></colgroup>
            <thead>
              <tr>
                <th scope="col">{t("historyStart")}</th><th scope="col">{t("job")}</th><th scope="col">{t("attemptResult")}</th>
                <th scope="col">{t("historyWhat")}</th><th scope="col" className="num">{t("duration")}</th><th scope="col"><span className="sr">{t("careOpen")}</span></th>
              </tr>
            </thead>
            <tbody>
              {week.runs.map(run => <Row key={run.job + run.run_id} run={run} />)}
            </tbody>
          </table>
          {week.runs.some(r => r.run_date) ? <p className="quiet" id="runDateNote">{t("rdHistoryNote")}</p> : null}
          {week.more > 0 && (
            <p className="more"><button type="button" className="bt" id="moreRuns" onClick={page.more}>{t("historyMore", { count: num(week.more) })}</button></p>
          )}
        </div>
      ) : (
        <div className="card"><Blank title={t("historyEmptyDay")} /></div>
      )}
    </>
  );
}

export function Page() {
  const { week, error: unread, refusal, run } = page.store.use();
  const error = refusal || unread;
  const where = page.address();
  if (where.run && where.job)
    return (
      <>
        <div id="error" role="alert">{error}</div>
        {run ? <RunView d={run} /> : error ? <a className="bt" {...follow({})}>{t("runHistory")}</a> : <p className="quiet">{t("careLoading")}</p>}
      </>
    );
  return (
    <>
      <div className="heading" data-bar="page">
        <h1>{t("runHistory")}</h1>
        <select id="jobFilter" aria-label={t("job")} value={where.job ?? ""} hidden={!week?.any}
          onChange={e => page.go({ job: e.currentTarget.value || null, day: where.day })}>
          <option value="">{t("historyAllJobs")}</option>
          {week?.choices.map(j => <option key={j.id} value={j.id}>{j.name}</option>)}
        </select>
      </div>
      <div id="error" role="alert">{error}</div>
      {week && !week.any ? null : <Days />}
      <Runs />
    </>
  );
}
