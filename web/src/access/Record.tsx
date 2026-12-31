// Who did what: one group for each person, or everything by time. Like entries
// in a row are one line, which opens.
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { fill, t } from "../core/i18n.ts";
import type { Key } from "../core/i18n.ts";
import { ask, useLoad } from "./api.ts";
import { has } from "../core/can.ts";
import { rowsText } from "../jobs/model.ts";
import { Head } from "./Head.tsx";
import type { Tab } from "./Head.tsx";
import { Icon } from "./icons.tsx";
import { joined, joinedDetail, times, when } from "./model.ts";
import type { Entry, Jobs } from "./model.ts";
import { Avatar, JobName, Name, Waiting } from "./parts.tsx";
import { actionName, dayTime, detailOf, roleName, timeOnly } from "./words.ts";

const KINDS = ["run", "change", "download", "ai", "signin", "fail"] as const;
type Kind = (typeof KINDS)[number];
const KIND_NAMES: Record<Kind, Key> = {
  run: "acKindRun", change: "acKindChange", download: "acKindDownload", ai: "acKindAi", signin: "acKindSignin", fail: "acKindFail",
};
type Counts = Record<Kind, number>;
/** Of the list by person: person, role, last entry and a count of each kind. */
const COLUMNS = 3 + KINDS.length;

interface Person {
  key: string | number;
  name: string;
  role: string | null;
  special: "schedule" | "cli" | null;
  last: Pick<Entry, "time" | "action" | "kind" | "job" | "table" | "detail">;
  counts: Counts;
  total: number;
}
interface Query {
  days: number;
  kind?: Kind;
  search?: string;
}

const personName = (p: { name: string; special?: string | null; person?: string | number }) => {
  const special = p.special ?? p.person;
  return special === "schedule" ? t("acScheduleRuns") : special === "cli" ? t("acCommandLine") : p.name;
};
const Face = ({ name, special }: { name: string; special?: string | number | null }) =>
  special === "schedule" || special === "cli" ? (
    <i className="acAv svc"><Icon name={special === "schedule" ? "clock" : "term"} /></i>
  ) : (
    <Avatar name={name} />
  );
const failed = (e: Entry) => e.kind === "fail";
/** The action in words; a failed one says so unless the words already do. */
const did = (e: Entry) =>
  actionName(e.action, e.kind) +
  (failed(e) && !["refused", "run_failed", "sign_in_failed"].includes(e.action) ? " · " + t("acFailedMark") : "");

interface Page {
  rows: Entry[];
  jobs?: Jobs;
  more: boolean;
}

/** Every entry of one query, a page at a time. */
function useRows(query: Query & { person?: string | number }) {
  const key = JSON.stringify(query);
  const first = useLoad(() => ask<Page>("audit_list", query), [key]);
  const [older, setOlder] = useState<Page & { key: string; error?: string; busy?: boolean }>({ key: "", rows: [], more: true });
  const asked = useRef("");
  const added = older.key === key ? older : { key, rows: [] as Entry[], jobs: {} as Jobs, more: true as boolean, busy: false, error: "" };
  const rows = first.data ? [...first.data.rows, ...added.rows] : undefined;
  const more = first.data?.more && added.more;
  const load = async () => {
    if (asked.current === key || !rows) return;
    asked.current = key;
    setOlder({ ...added, key, busy: true, error: "" });
    try {
      const last = rows.at(-1)!;
      const next = await ask<Page>("audit_list", { ...query, before: [last.time, last.id] });
      // Another question may have been asked meanwhile: this answer is not for it.
      if (asked.current === key) setOlder({ key, rows: [...added.rows, ...next.rows], jobs: { ...added.jobs, ...next.jobs }, more: next.more });
    } catch (e) {
      if (asked.current === key) setOlder({ ...added, key, error: (e as Error).message });
    } finally {
      if (asked.current === key) asked.current = "";
    }
  };
  return { rows, jobs: { ...first.data?.jobs, ...added.jobs }, more, load, busy: added.busy, error: first.error || added.error, reload: first.reload, loading: first.loading };
}

/** The rows of the entries: a line for each group, and under an opened one its entries. */
function Entries({ rows, render }: {
  rows: Entry[];
  render: (e: Entry, more: { key: string; sub?: boolean; text: ReactNode; span: string; since?: string }) => ReactNode;
}) {
  const [opened, setOpened] = useState<string[]>([]);
  return joined(rows).map((group) => {
    const e = group[0]!;
    const last = group.at(-1)!;
    const key = [e.person, e.action, e.job, e.table, last.time].join("\0");
    if (group.length === 1) {
      const text = e.count > 1 ? fill(t("acTimes"), { action: did(e), count: e.count }) : did(e);
      return render(e, { key, text, span: dayTime(e.time) });
    }
    const isOpen = opened.includes(key);
    return [
      // One line has no one run; of the saves it links to all they changed.
      render({ ...e, detail: joinedDetail(group), ran: undefined }, {
        key,
        since: last.change?.record,
        span: `${dayTime(last.time)}–${timeOnly(e.time)}`,
        text: (
          <button type="button" className="twist" aria-expanded={isOpen} onClick={() => setOpened(isOpen ? opened.filter((k) => k !== key) : [...opened, key])}>
            <Icon name={isOpen ? "down" : "chev"} />
            {fill(t("acTimes"), { action: did(e), count: times(group) })}
          </button>
        ),
      }),
      ...(isOpen ? group.map((one, i) => render(one, { key: key + i, sub: true, text: did(one), span: timeOnly(one.time) })) : []),
    ];
  });
}

/** A save's version, which opens what it changed for whoever may see jobs. */
function Saved({ entry, file, since }: { entry: Entry; file?: string; since?: string }) {
  const said = detailOf(entry.action, entry.detail);
  if (!entry.change || !file || !has("jobs.view")) return <>{said}</>;
  const address = new URLSearchParams({ file, change: entry.change.record });
  if (since && since !== entry.change.record) address.set("since", since);
  return <a href={"/?" + address}>{said || t("acSeeChange")}</a>;
}

function Target({ entry, jobs, since }: { entry: Entry; jobs: Jobs; since?: string }) {
  const job = entry.job === null ? undefined : jobs[entry.job];
  const name = entry.job ?? entry.table;
  return (
    <td>
      {entry.job === null ? entry.table : <JobName id={entry.job} name={job?.name} />}
      <span className={name ? "det" : "acMu"}>
        {entry.ran?.error ?? (entry.ran?.rows === undefined ? <Saved entry={entry} file={job?.file} since={since} /> : rowsText(entry.ran.rows))}
      </span>
    </td>
  );
}

function Older({ found, cols }: { found: ReturnType<typeof useRows>; cols: number }) {
  if (!found.more && !found.error) return null;
  return (
    <tr>
      <td colSpan={cols}>
        <div className="acMore">
          {found.error && <span className="acBad" role="alert">{found.error}</span>}
          <button type="button" className="bt s" disabled={found.busy} onClick={found.rows ? found.load : found.reload}>
            {found.rows ? t("acOlder") : t("acRetry")}
          </button>
        </div>
      </td>
    </tr>
  );
}

function OfPerson({ person, query }: { person: Person; query: Query }) {
  const found = useRows({ ...query, person: person.key });
  if (!found.rows)
    return (
      <tr className="entry">
        <td colSpan={COLUMNS}><Waiting error={found.error} retry={found.reload} /></td>
      </tr>
    );
  return (
    <>
      <Entries
        rows={found.rows}
        render={(e, { key, sub, text, span, since }) => (
          <tr key={key} className={"entry" + (sub ? " sub" : "")}>
            <td className="t">{span}</td>
            <td className={failed(e) ? "acBad" : undefined}><b>{text}</b></td>
            <Target entry={e} jobs={found.jobs} since={since} />
            <td colSpan={KINDS.length} />
          </tr>
        )}
      />
      <Older found={found} cols={COLUMNS} />
    </>
  );
}

const Count = ({ n, hot }: { n: number; hot?: boolean }) => (
  <td className={"n" + (hot && n ? " hot" : "")}>{n ? <b>{n}</b> : <span>·</span>}</td>
);

function ByPerson({ query }: { query: Query }) {
  const found = useLoad(() => ask<{ people: Person[]; total: Counts; jobs?: Jobs }>("audit_people", query), [JSON.stringify(query)]);
  const [opened, setOpened] = useState<(string | number)[]>([]);
  if (!found.data) return <Waiting error={found.error} retry={found.reload} />;
  const { people, total, jobs = {} } = found.data;
  if (!people.length) return <p className="card acState">{t("acNoRecord")}</p>;
  const special = people.findIndex((p) => p.special);
  return (
    <div className="card acTable acRecord" aria-busy={found.loading}>
      {found.error && <p className="acError" role="alert">{found.error}</p>}
      <table>
        <thead>
          <tr>
            <th scope="col">{t("acColPerson")}</th>
            <th scope="col">{t("acColRole")}</th>
            <th scope="col">{t("acColLast")}</th>
            {KINDS.map((k) => <th scope="col" className="n" key={k}>{t(KIND_NAMES[k])}</th>)}
          </tr>
        </thead>
        {people.map((p, i) => {
          const isOpen = opened.includes(p.key);
          const name = personName(p);
          return (
            <tbody key={p.key}>
              <tr className={(p.counts.fail ? "odd" : "") + (isOpen ? " opened" : "") + (i === special ? " first" : "")}>
                <th scope="row">
                  <button type="button" className="twist" aria-expanded={isOpen} onClick={() => setOpened(isOpen ? opened.filter((k) => k !== p.key) : [...opened, p.key])}>
                    <Icon name={isOpen ? "down" : "chev"} />
                    <Face name={name} special={p.special} />
                    <Name name={name} />
                  </button>
                </th>
                <td className="acMu">{p.role ? roleName(p.role, [], p.role) : p.special ? "" : t("acRoleWaiting")}</td>
                <td className="last">
                  {!isOpen && (
                    <div>
                      <span className="when">{dayTime(p.last.time)}</span>
                      <span>
                        {actionName(p.last.action, p.last.kind)}{" "}
                        <span className="acMu">{p.last.job === null ? p.last.table : <JobName id={p.last.job} name={jobs[p.last.job]?.name} />}</span>
                      </span>
                    </div>
                  )}
                </td>
                {KINDS.map((k) => <Count key={k} n={p.counts[k]} hot={k === "fail"} />)}
              </tr>
              {isOpen && <OfPerson person={p} query={query} />}
            </tbody>
          );
        })}
        <tfoot>
          <tr>
            <th scope="row" colSpan={3}>{t("acTotal", { count: KINDS.reduce((sum, k) => sum + total[k], 0) })}</th>
            {KINDS.map((k) => <Count key={k} n={total[k]} hot={k === "fail"} />)}
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

function ByTime({ query }: { query: Query }) {
  const found = useRows(query);
  if (!found.rows) return <Waiting error={found.error} retry={found.reload} />;
  if (!found.rows.length) return <p className="card acState">{t("acNoRecord")}</p>;
  return (
    <div className="card acTable acRecord" aria-busy={found.loading}>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("acColTime")}</th>
            <th scope="col">{t("acColWho")}</th>
            <th scope="col">{t("acColDid")}</th>
            <th scope="col">{t("acColTarget")}</th>
          </tr>
        </thead>
        <tbody>
          <Entries
            rows={found.rows}
            render={(e, { key, sub, text, span, since }) => (
              <tr key={key} className={"entry" + (sub ? " sub" : "")}>
                <td className="t">{span}</td>
                <td>
                  {!sub && (
                    <span className="acName">
                      <Face name={personName(e as { name: string; person?: string })} special={e.person} />
                      <Name name={personName(e as { name: string; person?: string })} />
                    </span>
                  )}
                </td>
                <td className={failed(e) ? "acBad" : undefined}><b>{text}</b></td>
                <Target entry={e} jobs={found.jobs} since={since} />
              </tr>
            )}
          />
          <Older found={found} cols={4} />
        </tbody>
      </table>
    </div>
  );
}

export function Record({ open }: { open: (tab: Tab) => void }) {
  const [view, setView] = useState<"person" | "time">("person");
  const [kind, setKind] = useState<Kind | "">("");
  const [days, setDays] = useState(7);
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  // Asked for once the typing pauses.
  useEffect(() => {
    const timer = setTimeout(() => setSearch(typed.trim()), 250);
    return () => clearTimeout(timer);
  }, [typed]);
  const query: Query = { days, ...(kind ? { kind } : {}), ...(search ? { search } : {}) };
  return (
    <>
      <Head tab="record" open={open} />
      <div className="acTools">
        <div className="acSeg" role="group" aria-label={t("acTabRecord")}>
          {(["person", "time"] as const).map((v) => (
            <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>
              {t(v === "person" ? "acByPerson" : "acByTime")}
            </button>
          ))}
        </div>
        <span className="acSpace" />
        <input type="search" aria-label={t("acFindJob")} placeholder={t("acFindJob")} value={typed} onChange={(e) => setTyped(e.target.value)} />
        <select aria-label={t("acAllKinds")} value={kind} onChange={(e) => setKind(e.target.value as Kind | "")}>
          <option value="">{t("acAllKinds")}</option>
          {KINDS.map((k) => <option key={k} value={k}>{t(KIND_NAMES[k])}</option>)}
        </select>
        <select aria-label={t("acDays", { days })} value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[1, 7, 30, 90].map((d) => <option key={d} value={d}>{t("acDays", { days: d })}</option>)}
        </select>
      </div>
      {view === "person" ? <ByPerson query={query} /> : <ByTime query={query} />}
    </>
  );
}
