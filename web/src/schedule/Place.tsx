// Who runs the schedule, this computer or Airflow: the bar which chooses, the
// line which says that Airflow needs a new file, and the column of that file.
import { useState } from "react";
import { t, fill } from "../core/i18n";
import { can, useMe } from "../core/can";
import { call, Failed, type Entry, type List } from "./api";
import { Box } from "./Dialogs";
import { Menu, type Frame } from "./Head";
import "./place.css";

export const onAirflow = (list: { runs_on?: "here" | "airflow" } | null) => list?.runs_on === "airflow";

type Answer = List & { saved: boolean; problems: { text?: string; message?: string }[]; by_hand: string | null; notice: string | null };

/** Nothing but ``schedule run`` can start a run here, as in a container: the
 * words are those of a server, and there is nothing to turn on or off. */
export const served = (list: List) => list.manual;

/** The two places, and the question before one is left for the other. */
function Choice({ list, read, say }: { list: List; read: (next?: List) => Promise<void>; say: (said: string, error: string) => void }) {
  const [asked, setAsked] = useState<"" | "here" | "airflow">("");
  const [busy, setBusy] = useState(false);
  const at = onAirflow(list) ? "airflow" : "here";
  const chooses = can("schedule_place") && list.file !== "broken";
  const choose = async () => {
    setBusy(true);
    try {
      const found = await call<Answer>("place", { place: asked, revision: list.revision });
      await read(found);
      say([found.by_hand, found.notice].filter(Boolean).join(" "), found.saved ? "" : found.problems.map((p) => p.text ?? p.message).join(" "));
    } catch (e) {
      if (e instanceof Failed && e.conflict) await read();
      say("", (e as Error).message);
    }
    setAsked("");
    setBusy(false);
  };
  return (
    <span className="scPlace">
      <b>{t("placeTitle")}</b>
      <span className="scTabs" role="group" aria-label={t("placeTitle")}>
        {(["here", "airflow"] as const).filter((place) => chooses || place === at).map((place) => (
          <button key={place} type="button" data-f={"sched:place:" + place} aria-pressed={at === place} disabled={busy}
            onClick={() => { if (place !== at) { say("", ""); setAsked(place); } }}>
            {place === "airflow" ? "Airflow" : t(served(list) ? "placeServer" : "placeHere")}
          </button>
        ))}
      </span>
      {asked && (
        <Box title={t(asked === "airflow" ? "placeToAirflow" : served(list) ? "placeToServer" : "placeToHere")} close={() => setAsked("")}>
          {asked === "airflow" ? (
            <>
              {/* Only what is on can be said to be turned off. */}
              {list.switched && <p>{t("placeTurnsOff")}</p>}
              {!list.switched && list.on && <p>{t("placeRunnerWaits")}</p>}
              <p>{t("placeKeeps")}</p>
              <p>{t("placeNeedsFile")}</p>
              {!!Object.keys(list.paused).length && <p className="scBox warn">{t("placeLocalPause", { jobs: Object.keys(list.paused).map((name) => (name === "all" ? t("schedAllJobs") : name)).join(", ") })}</p>}
            </>
          ) : (
            <>
              <p className="scBox warn">{t("placeDagsFirst")}</p>
              <p>{t(list.waiting ? "placeRunnerGoesOn" : "placeNothingStarts")}</p>
              {list.waiting && <p>{t("placeOthers")}</p>}
            </>
          )}
          <div className="scActions end">
            <button type="button" className="bt" data-f="sched:placeCancel" onClick={() => setAsked("")}>{t("connCancel")}</button>
            <button type="button" className="bt p" data-f="sched:placeYes" disabled={busy} onClick={() => void choose()}>
              {t(asked === "airflow" ? "placeUseAirflow" : served(list) ? "placeUseServer" : "placeUseHere")}
            </button>
          </div>
        </Box>
      )}
    </span>
  );
}

/** What the schedule tab leaves to be filled in (Head.tsx). ``list`` is null
 * until it is read. ``make`` opens the dialog of the Airflow file. */
export function useFrame(list: List | null, read: (next?: List) => Promise<void>, known: { id: string; name: string }[], make: () => void): Frame {
  const [[said, error], setSaid] = useState<[string, string]>(["", ""]);
  useMe();
  if (!list) return {};
  const names = new Map(known.map((x) => [x.id, x.name]));
  const choice = <Choice list={list} read={read} say={(next, wrong) => setSaid([next, wrong])} />;
  const told = (
    <>
      {said && <p className="scBox warn" role="status">{said}</p>}
      {error && <p className="scFail" role="alert">{error}</p>}
    </>
  );
  if (!onAirflow(list)) return { choice, above: told };
  return {
    choice,
    head: (
      <div className="card scHead">
        {choice}
        <span className="scSay"><span className="mu">{t(list.waiting ? "placeWaiting" : served(list) ? "placeOffServer" : "placeOffHere")}</span></span>
        {can("schedule_airflow") && <span className="scDo"><Menu list={list} airflow={make} /></span>}
      </div>
    ),
    above: (
      <>
        {told}
        <Notice list={list} name={(job) => names.get(job) ?? job} make={make} />
        <FileNote />
      </>
    ),
    column: {
      title: t("placeFile"),
      cell: (key) => {
        const entry = list.entries.find((e) => e.key === key);
        return entry ? <FileCell list={list} entry={entry} /> : "–";
      },
    },
  };
}

/** An entry of which Airflow runs nothing says why in its row, and needs no
 * file. One which only leaves some of its jobs out has a file like any other. */
const refused = (entry: Entry) =>
  entry.state === "left_out" || (!!entry.left_out.length && entry.jobs.every((job) => entry.not_running?.includes(job)));

/** One line above the table where Airflow has to be told of something. */
export function Notice({ list, name, make }: { list: List; name: (job: string) => string; make: () => void }) {
  if (!onAirflow(list) || !list.airflow) return null;
  const of = (state: "old" | "none") => list.entries
    .filter((e) => list.airflow!.entries[e.key] === state && !refused(e))
    .map((e) => (e.key === "all" ? t("schedAllJobs") : e.key === "maintain" ? t("schedCare") : name(e.name)));
  const old = of("old"), none = of("none");
  const removed = list.airflow.removed.map((x) => (x === "all" ? t("schedAllJobs") : x === "maintain" ? t("schedCare") : name(x)));
  if (!old.length && !none.length && !removed.length) return null;
  return (
    <div className="scBox warn scNotice" role="status">
      <div>
        {!!old.length && <p><b>{fill(t("placeChanged"), { names: old.join(", ") })}</b> {t("placeChangedNext")}</p>}
        {!!none.length && <p><b>{fill(t("placeNew"), { names: none.join(", ") })}</b></p>}
        {!!removed.length && <p><b>{fill(t("placeRemoved"), { names: removed.join(", ") })}</b> {t("placeRemovedNext")}</p>}
      </div>
      <span className="sp" />
      {can("schedule_airflow") && <button type="button" className="bt p" data-f="sched:makeFile" onClick={make}>{t("placeMake")}</button>}
    </div>
  );
}

const words = { current: "placeCurrent", old: "placeOld", none: "placeNone" } as const;
const tone = { current: "g", old: "o", none: "dashed" } as const;

export function FileCell({ list, entry }: { list: List; entry: Entry }) {
  if (refused(entry)) return <><b className="bad">{t("schedIsLeftOut")}</b>{entry.left_out.map((x) => <small key={x.job + x.code}>{x.text}</small>)}</>;
  const state = list.airflow?.entries[entry.key] ?? "none";
  const out = new Set(entry.left_out.map((x) => x.job)).size;
  return (
    <>
      <span className={"chip result " + tone[state]} data-file={state}>{t(words[state])}</span>
      {!!out && <small className="bad" title={entry.left_out.map((x) => x.text).join("\n")}>{t("placeSomeOut", { count: out })}</small>}
    </>
  );
}

/** "Current" says no more than what is known here. */
export function FileNote() {
  return <p className="scNote scCompares">{t("placeCompares")}</p>;
}
