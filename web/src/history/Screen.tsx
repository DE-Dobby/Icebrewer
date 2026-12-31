// The change history of the job which is open: its records, two versions drawn
// one above the other, and the settings of the history.
import { useEffect, useMemo, useRef, useState } from "react";
import { fill, lang, t } from "../core/i18n.ts";
import { can, useMe } from "../core/can.ts";
import { page } from "../core/session.ts";
import { state } from "../core/store.ts";
import { ask, post } from "./api.ts";
import { Details, Lines } from "./Details.tsx";
import { Flow } from "./Flow.tsx";
import { onceOnly } from "./Modal.tsx";
import {
  byDay, clock, drawing as draw, entry, headline, LIMIT_STEP, manyAuthors, moment, origin, PAGE, stepIds, troubleWords, unmerged, type Version as Graph,
} from "./model.ts";
import { Restore } from "./Restore.tsx";
import { noteStatus } from "./held.ts";
import { AskFirst, Settings } from "./Settings.tsx";
import { Sign } from "./Sign.tsx";
import { Unfound } from "./Unfound.tsx";
import { Step } from "./Step.tsx";
import { Part } from "../ui/Part.tsx";
import type { Compared, Item, Listing, Status, Version } from "./types.ts";
import { useAction } from "./useAction.ts";
import { unsaved } from "./unsaved.tsx";

/** The record to open at, and the first of several saves which led to it. */
export interface Wanted {
  record: string;
  since?: string;
}

/** The record before the first of the saves, to compare with. */
const beforeOf = (records: Item[], since?: string) => {
  const at = records.findIndex((r) => r.id === since);
  return at < 0 ? "" : records[at + 1]?.id ?? "";
};

/** The records which are not there yet: the job as it is on the disk. */
const NOW = "now";

interface Shown {
  key: string;
  difference: Compared | null;
  before: Graph | null;
  after: Graph | null;
  path: string;
  /** The old version which is looked at. */
  look: Version | null;
  broken: boolean;
}

const graphOf = (version: Version | null): Graph | null => version?.steps ? { steps: version.steps, ids: version.ids } : null;

/** The comparison of a linked record, asked for beside its list. */
let ahead: { job: string; after: string; answer: Promise<Compared> } | null = null;

function compare(job: string, before: string | null, after: string | null) {
  const early = ahead;
  ahead = null;
  return early && !before && early.job === job && early.after === after ? early.answer : ask<Compared>("compare", { job, before, after });
}

/** What one choice in the list shows. */
async function load(job: string, records: Item[], selected: string, against: string, looking: boolean): Promise<Shown> {
  const key = [selected, against, looking].join("|");
  const read = (record: string) => ask<Version>("read", { job, record });
  if (looking && selected !== NOW) {
    const found = await read(selected);
    return { key, difference: null, before: null, after: graphOf(found), path: found.path, look: found, broken: !found.steps };
  }
  let older: string | null = selected, newer: string | null = null;
  if (selected === NOW) older = records[0].id;
  else if (!against) [older, newer] = [null, selected];
  else if (against !== NOW) {
    const [a, b] = [records.findIndex((r) => r.id === selected), records.findIndex((r) => r.id === against)];
    [older, newer] = a > b ? [selected, against] : [against, selected];
  }
  const item = records.find((r) => r.id === selected);
  // The first record has nothing before it.
  if (item?.first && !against) {
    const found = await read(selected);
    return { key, difference: null, before: null, after: graphOf(found), path: found.path, look: null, broken: !found.steps };
  }
  const difference = await compare(job, older, newer);
  const [was, is] = await Promise.all([
    difference.before ? read(difference.before).catch(() => null) : null,
    newer ? read(newer) : null,
  ]);
  let now: Graph | null = null;
  if (!newer && !difference.unreadable) {
    const opened = await post<{ steps?: Record<string, any> }>("open", { job: state.job });
    if (opened.steps) now = { steps: opened.steps, ids: stepIds(opened.steps) };
  }
  // The places of the file are not part of a record, so both are laid out anew.
  for (const step of Object.values(now?.steps ?? {})) delete (step as any).x, delete (step as any).y;
  return {
    key, difference, before: graphOf(was), after: newer ? graphOf(is) : now,
    path: is?.path ?? was?.path ?? "", look: null, broken: difference.unreadable,
  };
}

function Entry({ item, on, authors, onPick }: { item: Item; on: boolean; authors: boolean; onPick: () => void }) {
  const { kind, title, lines } = entry(item, Object.fromEntries(Object.entries(state.N).map(([key, step]) => [key, step.n])));
  return (
    <li>
      <button type="button" className={"hsEntry" + (on ? " on" : "")} aria-current={on || undefined} onClick={onPick}>
        <Sign kind={kind} />
        <span className="hsText">
          <span className="hsTitle">
            <b title={title}>{title}</b>
            {!!item.version && <span className="chip ver">v{item.version}</span>}
            <time>{clock(item.at, lang())}</time>
          </span>
          {lines ? (
            <span className="hsValuesShort">
              <i>{t("histBeforeShort")}</i><span title={lines[0]}>{lines[0]}</span>
              <i className="now">{t("histAfterShort")}</i><b title={lines[1]}>{lines[1]}</b>
            </span>
          ) : !item.first && (
            <span className="hsChips">
              {item.counts.added > 0 && <span className="added">{fill(t("histAddedCount"), { count: item.counts.added })}</span>}
              {item.counts.removed > 0 && <span className="removed">{fill(t("histRemovedCount"), { count: item.counts.removed })}</span>}
              {item.counts.changed > 0 && <span className="changed">{fill(t("histChangedCount"), { count: item.counts.changed })}</span>}
            </span>
          )}
          {(origin(item) || authors) && (
            <span className="hsChips">
              {origin(item) && <span>{origin(item)}</span>}
              {authors && <small title={item.author}>{item.author}</small>}
            </span>
          )}
        </span>
      </button>
    </li>
  );
}

function View({ job, listing, selected, since, why, onRestore }: { job: string; listing: Listing; selected: string; since?: string; why: string; onRestore: (record: Item) => void }) {
  const { records } = listing;
  const [against, setAgainst] = useState(() => beforeOf(records, since));
  const [looking, setLooking] = useState(false);
  const [shown, setShown] = useState<Shown | null>(null);
  const [error, setError] = useState("");
  const [again, setAgain] = useState(0);
  const [detail, setDetail] = useState("");
  const body = useRef<HTMLDivElement>(null);
  const item = records.find((r) => r.id === selected) ?? null;
  const key = [selected, against, looking].join("|");
  useEffect(() => {
    // A late answer of an earlier choice is dropped.
    let stale = false;
    setError("");
    load(job, records, selected, against, looking).then(
      (found) => !stale && setShown(found),
      (e) => !stale && setError(e.message),
    );
    return () => void (stale = true);
  }, [job, listing, selected, against, looking, again]);

  const current = shown?.key === key && !error ? shown : null;
  const otherNames = useMemo(() => page.otherNames(), []);
  const drawing = useMemo(
    () => current && !current.broken ? draw(current.before, current.after, current.difference, otherNames) : null,
    [current],
  );
  const difference = current?.difference ?? null;
  const names = useMemo(
    () => Object.fromEntries([...(drawing?.before?.boxes ?? []), ...(drawing?.after?.boxes ?? [])].map((box) => [box.id.replace("\u0000", ""), box.name])),
    [drawing],
  );
  const title = selected === NOW ? t("histNotRecorded")
    : looking ? fill(t("histLookingAt"), { when: moment(item!.at, lang()) })
    : against ? t("histComparing")
    : fill(t("histChangedOn"), { when: moment(item!.at, lang()) });
  const before = item && !item.first ? records[records.indexOf(item) + 1] : undefined;
  useEffect(() => setDetail(""), [selected, against, looking]);
  const opened = difference?.changed.find((step) => step.id === detail);
  const pick = (id: string) => {
    if (difference?.changed.some((step) => step.id === id)) return setDetail(id);
    const found = body.current?.querySelector<HTMLElement>("#" + CSS.escape("hs-" + id));
    found?.scrollIntoView({ block: "start", behavior: "smooth" });
    found?.focus({ preventScroll: true });
  };
  return (
    <div className="hsView" ref={body}>
      <div className="hsHead">
        <div className="hsHeadTitle">
        <h3>{!!item?.version && selected !== NOW && <><span className="chip ver">v{item.version}</span>{" "}</>}{title}</h3>
        {difference && (
          <span className="hsChips">
            {difference.counts.added > 0 && <span className="added">{fill(t("histAddedCount"), { count: difference.counts.added })}</span>}
            {difference.counts.removed > 0 && <span className="removed">{fill(t("histRemovedCount"), { count: difference.counts.removed })}</span>}
            {difference.counts.changed > 0 && <span className="changed">{fill(t("histChangedCount"), { count: difference.counts.changed })}</span>}
          </span>
        )}
        </div>
        {item && (
          <div className="hsActions">
            {!looking && (
              <label>
                {t("histCompareWith")}{" "}
                <select value={against} onChange={(e) => setAgainst(e.target.value)}>
                  <option value="">{t("histBeforeIt")}</option>
                  <option value={NOW}>{t("histNow")}</option>
                  {records.map((r) => r.id !== selected && (
                    <option key={r.id} value={r.id}>{(r.version ? "v" + r.version + " · " : "") + moment(r.at, lang()) + " · " + headline(r).slice(0, 40)}</option>
                  ))}
                </select>
              </label>
            )}
            <button type="button" className="bt" aria-pressed={looking} onClick={() => setLooking(!looking)}>
              {looking ? t("histBackToChanges") : t("histLook")}
            </button>
            {can("changes_restore") && before && !looking && !against && <button type="button" className="bt" disabled={!!why} title={why} onClick={() => onRestore(before)}>{t("histRestoreBefore")}</button>}
            {can("changes_restore") && <button type="button" className="bt" disabled={!!why} title={why} onClick={() => onRestore(item)}>{t("histRestoreThis")}</button>}
          </div>
        )}
      </div>
      {unsaved() && <p className="hsNote">{t("histUnsavedNotIn")}</p>}
      {error && (
        <p className="hsError" role="alert">
          {error} <button type="button" className="bt" onClick={() => setAgain(again + 1)}>{t("histRetry")}</button>
        </p>
      )}
      {!current && !error && <p role="status">{t("histReading")}</p>}
      {current && (
        <>
          {opened && difference ? (
            <Step
              key={difference.before + opened.id + (difference.after ?? NOW)}
              job={job} step={opened} names={names} before={difference.before!} after={difference.after ?? NOW}
              when={difference.after ? records.find((r) => r.id === difference.after)?.at ?? null : null}
              onBack={() => setDetail("")}
            />
          ) : <>
          {difference && unmerged(difference) && <p className="hsWarn" role="alert">{t("histUnmerged")}</p>}
          {difference && <Unfound items={{ [job]: difference.unfound }} />}
          {current.broken && <p className="hsNote">{t("histNoDrawing")}</p>}
          {!current.broken && !drawing && <p className="hsNote">{t("histNoDrawing")}</p>}
          {drawing && (drawing.before || drawing.after) && <Flow drawing={drawing} onPick={pick} />}
          {difference && <Details difference={difference} path={current.path} names={names} />}
          {current.look && (
            <div className="hsDetails">
              {[[current.look.path, current.look.yaml], ...Object.entries(current.look.code)].map(([path, text]) => (
                <article key={path}>
                  <h4><code>{path}</code></h4>
                  <pre className="hsLines">{text}</pre>
                </article>
              ))}
            </div>
          )}
          </>}
        </>
      )}
    </div>
  );
}

/** The job's name in the history. A file which cannot be opened is named by its records. */
async function jobOf(status?: Status) {
  if (state.unopened) {
    const file = new URLSearchParams(location.search).get("file");
    if (file && status?.marked[file]) return status.marked[file]!;
  }
  if (typeof state.job === "string") return state.job;
  return (await post<{ job: string }>("progress", { job: state.job })).job;
}

/** The newest records, or those from the wanted one on, asked for in the pages the server gives. */
async function listOf(job: string, limit: number, wanted?: Wanted) {
  const list = await ask<Listing>("list", { job, limit: Math.min(limit, PAGE), ...wanted });
  const start = list.start ?? 0;
  while (list.records.length < Math.min(limit, list.total - start)) {
    const more = await ask<Listing>("list", { job, limit: Math.min(limit - list.records.length, PAGE), offset: start + list.records.length });
    if (!more.records.length) break;
    list.records.push(...more.records);
  }
  return list;
}

export function Screen({ wanted, onClose, onStep, onWrote }: {
  wanted?: Wanted;
  onClose: (reload: boolean) => void;
  onStep: (key: string) => void;
  /** A job file was written: the page is read again on leaving. */
  onWrote: () => void;
}) {
  const [tab, setTab] = useState<"records" | "settings">("records");
  const [status, setStatus] = useState<Status | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [listing, setListing] = useState<Listing | null>(null);
  const [selected, setSelected] = useState("");
  const [limit, setLimit] = useState(LIMIT_STEP);
  // A linked record is read with the one before it, not the list from the newest.
  const asked = useRef(wanted);
  const size = asked.current ? limit - LIMIT_STEP + 2 : limit;
  const [error, setError] = useState("");
  const [seen, setSeen] = useState(0);
  const [restoring, setRestoring] = useState<Item | null>(null);
  const [title, setTitle] = useState("");
  const [said, setSaid] = useState("");
  const refresh = () => setSeen((n) => n + 1);
  const action = useAction(refresh);
  useMe();
  // Whether and where records are kept is for an administrator.
  const settles = can("changes_settings");

  useEffect(() => {
    let stale = false;
    setError("");
    (async () => {
      const asking = ask<Status>("status");
      // A linked record does not wait for the status. Its file is open, which gives the job.
      const early = asked.current && jobOf().then(async (id) => {
        const { record, since } = asked.current!;
        if (!since) {
          ahead = { job: id, after: record, answer: ask<Compared>("compare", { job: id, before: null, after: record }) };
          ahead.answer.catch(() => {});
        }
        return { id, list: await listOf(id, size, asked.current) };
      });
      early?.catch(() => {});
      const found = await asking;
      if (stale) return;
      setStatus(found);
      noteStatus(found);
      if (!found.available) return;
      // A file which was never saved has no history.
      // null is the file the editor was started with.
      if (state.job && typeof state.job === "object" && state.job.fresh) return setListing({ records: [], total: 0, unrecorded: false });
      let id: string, list: Listing;
      if (early) ({ id, list } = await early);
      else {
        id = await jobOf(found);
        list = await listOf(id, size);
      }
      if (stale) return;
      setJob(id);
      setListing(list);
      setSelected((old) => {
        const want = old || asked.current?.record;
        return (want === NOW && list.unrecorded) || list.records.some((r) => r.id === want) ? want! : list.records[0]?.id ?? "";
      });
    })().catch((e) => !stale && setError(e.message));
    return () => void (stale = true);
  }, [limit, seen]);
  // A merge is finished outside of this window: look again on coming back.
  useEffect(() => {
    if (!status?.held) return;
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [status?.held]);
  const why = status?.held ? t("histHeldWhy") : "";

  const groups = useMemo(() => byDay(listing?.records ?? [], lang()), [listing]);
  const setMode = (mode: string) => action.act("mode", async () => void (await ask("settings", { mode })));
  const record = () =>
    action.act("record", async () => {
      const result = await ask<{ record: string | null }>("record", { ids: [job], ...(title.trim() ? { title: title.trim() } : {}) });
      setSaid(result.record ? t("histRecordedNow") : t("histNothingNew"));
      setTitle("");
      setSelected(result.record ?? "");
    });
  const close = () => onClose(false);
  const authors = manyAuthors(listing?.records ?? []);
  const marked = Object.keys(status?.marked ?? {});
  const trouble = status?.problem ?? status?.failure;
  const refused = Object.entries(status?.refused ?? {});

  return (
    <section className="hsPane" aria-label={t("histTitle")} onClickCapture={onceOnly}>
      <main>
        {(error || action.error) && (
          <p className="hsError" role="alert">
            {error || action.error}{" "}
            {error && <button type="button" className="bt" onClick={refresh}>{t("histRetry")}</button>}
          </p>
        )}
        {!status && !error && <p className="hsEmpty" role="status">{t("histReading")}</p>}
        {status && !status.available && (
          <div className="hsEmpty">
            <h3>{t("histNoGit")}</h3>
            <p>{t("histNoGitNext")}</p>
          </div>
        )}
        {status?.available && (
          <>
            {trouble && (
              <div className="hsWarn" role="alert">
                <b>{status.problem ? t("histUnreadable") : t("histNotWritten")}</b>
                <p>{troubleWords(trouble.code, trouble.detail)}</p>
                <p>{status.pending ? fill(t("histPending"), { count: status.pending }) : t("histSavedAnyway")}</p>
                <button type="button" className="bt" onClick={refresh}>{t("histRetry")}</button>
              </div>
            )}
            {status.held && (
              <p className="hsNote" role="status">
                {t(status.mode === "auto" ? "histHeld" : "histHeldOff")}
                {status.pending > 0 && " " + fill(t("histHeldKept"), { count: status.pending })}
              </p>
            )}
            {status.merging && !status.held && <p className="hsWarn" role="alert">{t("histMerging")}</p>}
            {marked.length > 0 && <p className="hsWarn" role="alert">{fill(t(status.held ? "histMarkedHeld" : "histMarked"), { files: marked.join(", ") })}</p>}
            {refused.map(([name, file]) => {
              const line = status.refused_lines[name];
              return <p key={name} className="hsWarn">{fill(t(line ? "histRefusedLine" : "histRefused"), { job: name, file, line: line ?? "" })}</p>;
            })}
            {/* Kept, hidden, where the role no longer allows it: what was typed stays. */}
            {tab === "settings" && (
              <div hidden={!settles}>
                <Part resetKey={seen}><Settings status={status} busy={!!action.busy} onMode={setMode} onChanged={refresh} onFiles={() => { onWrote(); refresh(); }} /></Part>
              </div>
            )}
            {!(tab === "settings" && settles) && (
              <>
                {status.ask && settles && <AskFirst busy={!!action.busy} offer={status.offer} onMode={setMode} />}
                {listing && job && listing.unrecorded && status.mode !== "off" && !status.ask && can("changes_record") && (
                  <div className="hsCard hsRecord">
                    <b>{t("histNotRecorded")}</b>
                    <form onSubmit={(e) => { e.preventDefault(); record(); }}>
                      <input type="text" maxLength={200} value={title} aria-label={t("histRecordTitle")} placeholder={t("histRecordTitle")} disabled={!!why} onChange={(e) => setTitle(e.target.value)} />
                      <button type="submit" className="bt p" disabled={!!action.busy || !!why} title={why}>{action.busy === "record" ? t("histWorking") : t("histRecordNow")}</button>
                    </form>
                  </div>
                )}
                {said && <p className="hsGood" role="status">{said}</p>}
                {/* A record just made is chosen before the list has it. */}
                {job && listing && (selected === NOW ? listing.records.length > 0 : listing.records.some((r) => r.id === selected)) && (
                  <Part key={selected} resetKey={listing}>
                    <View job={job} listing={listing} selected={selected} since={selected === asked.current?.record ? asked.current.since : undefined} why={why} onRestore={setRestoring} />
                  </Part>
                )}
                {listing && !listing.records.length && !(status.ask && settles) && (
                  <div className="hsEmpty">
                    <h3>{t("histNone")}</h3>
                    {job && <Unfound items={{ [job]: status.unfound[job] }} />}
                    <p>{!job ? t("histSaveFirst") : status.mode === "off" ? t("histNoneOff") : status.mode === "manual" ? t("histNoneManual") : t("histNoneAuto")}</p>
                  </div>
                )}
              </>
            )}
          </>
        )}
      </main>
      <aside aria-label={t("histRecords")}>
        <header>
          <h2>{t("histTitle")}</h2>
          {settles && <button type="button" className="bt" aria-pressed={tab === "settings"} disabled={!status?.available} onClick={() => setTab(tab === "settings" ? "records" : "settings")}>{t("histSettings")}</button>}
          <button type="button" className="hsClose" aria-label={t("close")} title={t("close")} onClick={close}>×</button>
        </header>
        <div className="hsList">
          {!listing && !error && status?.available !== false && <p role="status">{t("histReading")}</p>}
          {status && status.mode !== "auto" && !status.ask && <p className="hsNote">{status.mode === "off" ? t("histOffNow") : t("histManualNow")}</p>}
          {listing?.unrecorded && listing.records.length > 0 && (
            <button type="button" className={"hsEntry now" + (selected === NOW ? " on" : "")} onClick={() => { setTab("records"); setSelected(NOW); }}>
              <b>{t("histNotRecorded")}</b>
            </button>
          )}
          {!!listing?.start && (
            <button type="button" className="bt" onClick={() => { asked.current = undefined; setLimit(LIMIT_STEP); refresh(); }}>{t("histNewest")}</button>
          )}
          {groups.map((group) => (
            <section key={group.title}>
              <h4>{group.title}</h4>
              <ul>
                {group.items.map((item) => <Entry key={item.id} item={item} authors={authors} on={item.id === selected} onPick={() => { if (asked.current) asked.current = { record: asked.current.record }; setSaid(""); setTab("records"); setSelected(item.id); }} />)}
              </ul>
            </section>
          ))}
          {listing && listing.total > (listing.start ?? 0) + listing.records.length && (
            <div className="hsMore">
              {!listing.start && <p className="mu">{fill(t("histShowing"), { shown: listing.records.length, total: listing.total })}</p>}
              <button type="button" className="bt" disabled={listing.records.length < Math.min(size, listing.total - (listing.start ?? 0))} onClick={() => setLimit(limit + LIMIT_STEP)}>{t("histOlder")}</button>
            </div>
          )}
        </div>
      </aside>
      {restoring && job && can("changes_restore") && (
        <Restore job={job} record={restoring.id} at={restoring.at} why={why} onClose={() => { setRestoring(null); refresh(); }} onDone={() => { onWrote(); }} onFinish={() => onClose(true)} onSnapshots={onStep} />
      )}
    </section>
  );
}
