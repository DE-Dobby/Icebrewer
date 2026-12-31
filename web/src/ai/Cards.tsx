// One turn of the talk: the person's sentence, a draft, an answer, the way to
// another screen, what went wrong, or what the person did.
import { useEffect, useState } from "react";
import { has } from "../core/can.ts";
import { t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { state } from "../core/store.ts";
import { openSchedule } from "../editor/schedule.tsx";
import { timingOf } from "../schedule/timing.ts";
import { openSide } from "../editor/side.ts";
import { openConnections } from "../core/session.ts";
import { calculation, columnsFirst, byTable, sourceName, stopping, stopReason, holdsApply, unchosen } from "./model.ts";
import { guessed, runsToo } from "./may.ts";
import { addChosen, again, apply, asChange, cancel, connectAi, discard, goOnFrom, jobName, mend, numberOf, queue, reopen, s, view, look, reuse, readAs, savedTables } from "./session.ts";
import { Ask, Settings, Yaml } from "./Review.tsx";
import { Chips } from "./Screens.tsx";
import { Dialog, Retried, Table } from "./parts.tsx";
import { Actions, Why } from "./Why.tsx";
import { many, rowCount, said } from "./words.ts";
import { timingOfWords, type Facts, type Turn } from "./talk.ts";
import type { Draft } from "./types.ts";

const STEP_WORDS = { busy: "aiStepBusy", busy_here: "aiStepBusyHere", reading: "aiStepReading", asking: "aiStepAsking", checking: "aiStepChecking", calculating: "aiStepCalculating", correcting: "aiStepCorrecting" } as const;

export function Waiting() {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, []);
  const p = s.progress, step = p?.step ?? "reading";
  const seconds = Math.max(0, Math.floor((now - s.since) / 1000));
  return (
    <div className="aiWait">
      <span className="aiDot" aria-hidden="true" />
      <span role="status">{t(STEP_WORDS[step as keyof typeof STEP_WORDS] ?? "aiStepAsking")}</span>
      <span className="aiMuted">{said("aiSeconds", { n: num(seconds) })}</span>
      {!!p?.received && <span className="aiMuted">{said("aiReceived", { n: num(p.received) })}</span>}
      {(p?.attempt ?? 1) > 1 && <span className="aiMuted">{said("aiAttempt", { n: p!.attempt })}</span>}
      <span className="aiSp" />
      {/* The button goes with its request: the keyboard is back in the box. */}
      <button type="button" className="bt" onClick={() => { cancel(); document.getElementById("aiText")?.focus(); }}>{t("talkStop")}</button>
    </div>
  );
}

/** What the draft did, in the words of its steps, where the server gave none. */
function summary(draft: Draft, turn: Turn) {
  const { added, changed, removed } = draft.changes, ev = draft.evidence;
  if (turn.repair) {
    const gone = ev?.columns.missing[0], came = ev?.pairs[0]?.new;
    if (gone && came && ev?.kind === "rows") return gone + " → " + came;
    return ev?.kind === "result" ? t("aiRepairFound") : t("aiRepairGuess");
  }
  if (turn.mode === "change_step") return t("aiChangedStep");
  if (turn.mode !== "change_job") return many("aiMadeSteps", added.length);
  return [added.length && many("aiStepsAdded", added.length), changed.length && many("aiStepsChanged", changed.length),
    removed.length && many("aiStepsRemoved", removed.length)].filter(Boolean).join(", ") || t("aiNoChange");
}

const number = (v: number | null | undefined) => (v == null ? "–" : num(v));
/** A decimal text of a sum, with commas and every digit. */
const amount = (v: string | number | null | undefined) =>
  v == null ? "–" : String(v).replace(/^(-?)(\d+)/, (_, sign: string, whole: string) => sign + whole.replace(/\B(?=(\d{3})+$)/g, ","));
const rows = (v: number | null | undefined) => (v == null ? "–" : rowCount(v));

interface Line { label: string; value: React.ReactNode; note?: string }
/** The numbers of a change: the server's receipt, or else what the draft holds. */
function receiptLines(draft: Draft, turn: Turn): Line[] {
  const found = turn.receipt, lines: Line[] = [{ label: t("talkChanged"), value: found?.changes?.length ? found.changes.join(" · ") : summary(draft, turn) }];
  if (found?.tables?.length) {
    for (const table of found.tables) {
      const [before, after] = table.rows ?? [null, null];
      const label = found.tables.length > 1 ? table.name : t("talkResult");
      // A load which adds rows is compared by what it adds.
      const added = table.compares === "added";
      if (after != null) lines.push({ label: added ? (found.tables.length > 1 ? said("talkAddedOf", { table: table.name }) : t("talkAdded")) : label, value: before == null || before === after ? rows(after) : number(before) + " → " + rows(after), note: table.new ? t("aiNewTable") : undefined });
      if (table.days?.after) {
        const day = (x: string) => x.replace(/[ T]00:00:00.*$/, "");
        const { column, before: was, after: is } = table.days;
        const changed = was && (day(was[0]) !== day(is![0]) || day(was[1]) !== day(is![1]));
        // A line may end between two dates, never inside one.
        const range = (x: [string, string], then = "") => <><span className="aiSpan">{day(x[0]) + " ~"}</span> <span className="aiSpan">{day(x[1]) + then}</span></>;
        lines.push({ label: said("talkDays", { column }), value: changed ? <>{range(was, " →")} {range(is!)}</> : range(is!) });
      }
      for (const sum of table.sums ?? []) {
        lines.push(sum.before === sum.after
          ? { label: said(added ? "talkAddedSum" : "talkSum", { column: sum.column }), value: amount(sum.after), note: t("talkSame") }
          : { label: said(added ? "talkAddedSum" : "talkSum", { column: sum.column }), value: sum.before == null ? amount(sum.after) : amount(sum.before) + " → " + amount(sum.after) });
      }
    }
    return lines;
  }
  if (turn.mode === "change_step" && draft.step_diff) {
    const d = draft.step_diff;
    if (d.removed || d.added) lines.push({ label: t("talkResult"), value: d.removed ? many("aiRowsOut", d.removed) : many("aiRowsIn", d.added!) });
    return lines;
  }
  for (const target of draft.targets) {
    if (target.rows == null) continue;
    const label = draft.targets.length > 1 ? target.table : t("talkResult");
    lines.push({ label, value: target.existing_rows != null && target.existing_rows !== target.rows ? number(target.existing_rows) + " → " + rows(target.rows) : rows(target.rows), note: target.new_table ? t("aiNewTable") : undefined });
    const [name, now] = Object.entries(target.totals ?? {})[0] ?? [];
    const before = name ? target.before_totals?.[name] : undefined;
    if (before !== undefined && !turn.repair) {
      lines.push(before === now ? { label: said("talkSum", { column: name }), value: num(Number(now)), note: t("talkSame") }
        : { label: said("talkSum", { column: name }), value: num(Number(before)) + " → " + num(Number(now)) });
    }
  }
  return lines;
}

const Lines = ({ lines }: { lines: Line[] }) => (
  <dl className="aiLinesOf">
    {lines.map((x, i) => (
      <div key={i}><dt>{x.label}</dt><dd>{x.value}{x.note && <small> {x.note}</small>}</dd></div>
    ))}
  </dl>
);

function Open({ turn }: { turn: Turn }) {
  const draft = s.draft!, [yaml, setYaml] = useState(false), [asking, setAsking] = useState(false);
  const late = !!draft.not_calculated, stops = stopping(draft), proof = calculation(draft);
  const questions = columnsFirst(draft.questions);
  const held = questions.some((q) => holdsApply(q, queue.pending(q.id)));
  const made = questions.filter((q) => !unchosen(q, queue.pending(q.id)));
  const guess = guessed(draft, turn.receipt?.guessed), run = !guess && runsToo(draft);
  const from = numberOf(turn.base ?? null);
  // What was pressed for this draft may be gone, as a suggestion's button is:
  // the keyboard comes here then, and stays in the box where one is writing.
  useEffect(() => {
    if (document.activeElement === document.body) document.getElementById("aiDraft")?.focus({ preventScroll: true });
  }, [turn.id]);
  return (
    <div className="aiCardTalk open" id="aiDraft" tabIndex={-1} role="group" aria-label={said("talkDraft", { n: turn.n })}>
      <div className="aiCardHead">
        <b>{turn.repair ? t("talkRepair") : said("talkDraft", { n: turn.n })}</b>
        {from != null && <span className="aiMuted">{said("talkFrom", { n: from })}</span>}
        <span className="aiSp" />
        {draft.evidence?.kind === "none" ? <span className="aiTag guess">{t("aiGuess")}</span>
          : stops.length || proof === "no" ? null : <span className="aiCalculated">{proof === "partly" ? t("aiPartlyCalculated") : t("aiCalculated")}</span>}
        {proof === "no" && <span className="aiTag draft">{t("aiNotCalculated")}</span>}
      </div>
      {s.why && (
        <div className="aiOdd">
          <p className="aiWhat" role="alert">{s.why.what}</p>
          <p className="aiWhose">{s.why.whose_text}</p>
          <Actions why={s.why} at={turn} />
        </div>
      )}
      {turn.gone && (
        <div className="aiGoneWays" role="group" aria-label={turn.gone.column}>
          {turn.gone.options.map((o, i) => <button key={i} type="button" className={"aiOption" + (i === turn.gone!.chosen ? " on" : "")} aria-pressed={i === turn.gone!.chosen} disabled={s.phase === "waiting"} onClick={() => { if (i !== turn.gone!.chosen) void mend(i, turn); }}>{said(o.how === "use" ? "aiGoneUse" : "aiGoneDrop", { column: o.column })}</button>)}
          <button type="button" className="aiOption" onClick={() => look(turn.gone!.step)}>{t("aiGoneLook")}</button>
        </div>
      )}
      <Lines lines={receiptLines(draft, turn)} />
      {turn.receipt?.tables?.some((x) => x.compares === "added") && <p className="aiNote">{t("talkAddedSince")}</p>}
      {turn.receipt?.tables?.some((x) => x.data_moved) && <p className="aiNote">{t("talkDataMoved")}</p>}
      {draft.no_result && <p className="aiNote">{draft.no_result}</p>}
      {turn.repair && draft.evidence?.message && <p className="aiNote">{draft.evidence.kind === "none" && <span className="aiTag guess">{t("aiGuess")}</span>} {draft.evidence.message}</p>}
      {(turn.mode === "change_step" || turn.repair) && <Settings draft={draft} />}
      {!!made.length && !turn.repair && turn.mode !== "change_step" && <h3 className="aiAsks">{many("aiChoices", byTable(made).length)}</h3>}
      {byTable(questions).map((group) => group.length === 1 ? <Ask key={group[0].id} q={group[0]} at={turn} />
        : <div key={group[0].id} className="aiOneTable">{group.map((q) => <Ask key={q.id} q={q} at={turn} />)}</div>)}
      {draft.notes.map((note, i) => <p key={i} className="aiNote">{note}</p>)}
      {draft.targets.flatMap((target) => [
        ...(target.error && target.error !== stopReason(draft) ? [<p key={target.key} className="aiBad">{target.error}</p>] : []),
        ...target.checks.filter((c) => !c.ok).map((c, i) => <p key={target.key + i} className="aiBad">{said("aiCheckBad", { rule: c.rule, columns: c.columns?.join(", ") ?? "", count: num(c.new ?? 0) })}</p>),
      ])}
      {turn.repair && draft.evidence?.failed.table && <p className="aiNote">{said("aiTableKept", { table: draft.evidence.failed.table })}</p>}
      {(!!stops.length || s.notice || s.choiceError) && (
        <div className="aiWarn" role="alert">
          {!!stops.length && <p>{t("aiWouldStop")} {stopReason(draft)}</p>}
          {s.notice && <p>{s.notice}</p>}
          {s.choiceError && <p>{s.choiceError}</p>}
        </div>
      )}
      {!!turn.receipt?.guessed?.length && <p className="aiNote">{said("talkGuessed", { names: turn.receipt.guessed.join(", ") })}</p>}
      {late && <p className="aiLate">{t("aiUnproven")}</p>}
      <div className="aiDo">
        <button type="button" className="bt p" id="aiApply" disabled={s.applying || !!state.busy || !!turn.applied || held} aria-describedby={held ? "aiFirst" : undefined} onClick={() => late ? setAsking(true) : void apply(run)}>
          {t(turn.applied ? "talkWasApplied" : run ? "aiApplyRun" : "aiApply")}
        </button>
        {held && !turn.applied && <span className="aiFirst" id="aiFirst">{t("talkChooseFirst")}</span>}
        {!!draft.yaml_before && !turn.repair && <button type="button" className="bt" onClick={() => setYaml(true)}>{t("aiYaml")}</button>}
        <span className="aiSp" />
        {/* What is in the job is taken out by undo, not thrown away here. */}
        {!turn.applied && <button type="button" className="aiLink" id="aiDiscard" onClick={() => void discard()}>{t("aiDiscard")}</button>}
      </div>
      {/* Below the buttons: the press which ends the typing of a name must still find Apply where it was. */}
      {queue.busy() && <p className="aiMuted" role="status">{t("aiRecalculating")}</p>}
      <Retried sent={s.retried} />
      {asking && (
        <Dialog title={t("aiUnproven")} close={() => setAsking(false)}>
          <div className="aiAsk">
            {draft.notes.map((note) => <p key={note}>{note}</p>)}
            <button type="button" className="bt" id="aiApplyAnyway" onClick={() => { setAsking(false); void apply(); }}>{t("aiApplyAnyway")}</button>
            <button type="button" className="bt p" autoFocus onClick={() => setAsking(false)}>{t("connCancel")}</button>
          </div>
        </Dialog>
      )}
      {yaml && <Yaml draft={draft} shut={() => setYaml(false)} />}
    </div>
  );
}

/** The card with Apply is the one whose draft the canvas shows; all others are
 * one line. */
function Change({ turn }: { turn: Turn }) {
  const open = !!turn.id && s.id === turn.id;
  if (open && s.draft && s.view === turn.id) return <Open turn={turn} />;
  const title = [said("talkDraft", { n: turn.n }), turn.title].filter(Boolean).join(" · ");
  return (
    <div className={"aiCardTalk folded" + (open ? " open" : "")}>
      <span className="aiFold" title={title}>{title}</span>
      {turn.applied ? <span className="aiCalculated">{t("talkWasApplied")}</span>
        : turn.dropped ? <span className="aiMuted">{t("talkWasDropped")}</span>
          : open ? <span className="aiMuted">{t("talkNextFrom")}</span> : null}
      {!!turn.id && !turn.dropped && (
        s.opening === turn.id ? <span className="aiMuted" role="status">{t("aiRecalculating")}</span> : (
          <>
            <button type="button" className="bt" aria-label={said("talkShowOf", { n: turn.n })} onClick={() => void view(turn.id!)}>{t("talkShowShort")}</button>
            {!open && <button type="button" className="bt" aria-label={said("talkGoOnOf", { n: turn.n })} onClick={() => void goOnFrom(turn.id!)}>{t("talkGoOn")}</button>}
          </>
        )
      )}
    </div>
  );
}

const when = (at?: string) => {
  if (!at) return "";
  const d = new Date(at);
  const two = (n: number) => String(n).padStart(2, "0");
  return Number.isNaN(d.getTime()) ? at : two(d.getMonth() + 1) + "/" + two(d.getDate()) + " " + two(d.getHours()) + ":" + two(d.getMinutes());
};

/** What run history says changed since the last success. Nothing here is a guess. */
function Since({ facts }: { facts: Facts }) {
  const lines: Line[] = [];
  const many_ = (facts.sources?.length ?? 0) > 1;
  for (const source of facts.sources ?? []) {
    const of = many_ ? source.step + " · " : "";
    const gone = source.columns_gone ?? [], fresh = source.columns_new ?? [];
    if (gone.length || fresh.length) lines.push({ label: of + t("talkColumns"), value: [...gone.map((c) => "− " + c), ...fresh.map((c) => "+ " + c)].join("  ") });
    for (const [column, was, now] of source.types ?? []) lines.push({ label: of + column, value: was + " → " + now });
    if (source.rows) lines.push({ label: of + t("talkSourceRows"), value: number(source.rows[0]) + " → " + number(source.rows[1]) });
  }
  for (const step of facts.steps ?? []) if (step.rows) lines.push({ label: said("talkStepRows", { step: step.step }), value: number(step.rows[0]) + " → " + number(step.rows[1]) });
  if (facts.job_changed != null) lines.push({ label: t("talkJobFile"), value: facts.job_changed ? t("talkFileChanged") + (facts.version ? " (v" + facts.version[0] + " → v" + facts.version[1] + ")" : "") : t("talkFileSame") });
  return (
    <>
      <div className="aiCardTalk">
        <div className="aiCardHead">
          <b>{t("talkSince")}</b><span className="aiSp" />
          {facts.good && <span className="aiMuted">{when(facts.good.at)} ↔ {when(facts.at)}</span>}
        </div>
        <Lines lines={lines} />
      </div>
      <p className="aiNote">
        {t("talkFacts")}
        {facts.run && <> · <a href={"/history?job=" + encodeURIComponent(jobName().replace(/\.ya?ml$/, "")) + "&run=" + encodeURIComponent(facts.run)}>{t("talkOpenRun")}</a></>}
      </p>
    </>
  );
}

function Ways({ turn }: { turn: Turn }) {
  const gone = turn.gone!;
  return (
    <div className="aiGoneWays" role="group" aria-label={gone.column}>
      {gone.options.map((o, i) => <button key={i} type="button" className="bt" disabled={s.phase === "waiting"} onClick={() => void mend(i, turn)}>{said(o.how === "use" ? "aiGoneUse" : "aiGoneDrop", { column: o.column })}</button>)}
      <button type="button" className="bt" onClick={() => look(gone.step)}>{t("aiGoneLook")}</button>
    </div>
  );
}

/** Which draft an answer was worked out on, where it is not the job: the server
 * says so, or else the answer went on from one. */
function OfDraft({ turn }: { turn: Turn }) {
  const about = turn.reply?.about;
  const n = about === "job" ? undefined : (about === "draft" ? turn.reply!.number : undefined) ?? (s.turns.some((x) => x.id === turn.base && x.applied) ? undefined : numberOf(turn.base ?? null));
  if (n == null) return null;
  // Applied since it was answered, it is no longer called waiting.
  const applied = s.turns.some((x) => x.n === n && x.applied);
  return <p className="aiOfDraft">{said(applied ? "talkOfDraftDone" : "talkOfDraft", { n })}</p>;
}

function Answered({ turn }: { turn: Turn }) {
  const reply = turn.reply ?? {}, table = reply.table, found = table?.rows;
  const types = found && table.columns.map((_, i) => (found.every((r) => r[i] == null || typeof r[i] === "number" || /^-?\d+(\.\d+)?$/.test(String(r[i]))) ? "int" : ""));
  return (
    <>
      <OfDraft turn={turn} />
      {turn.text && <p className="aiSaid">{turn.text}</p>}
      {reply.facts && <Since facts={reply.facts} />}
      {table && found && (
        <div className="aiAllRows" tabIndex={0} role="region" aria-label={t("talkRows")}>
          <Table columns={table.columns.map((name, i) => ({ name, type: types![i] }))}
            rows={found.map((r) => r.map((v) => (v == null ? null : String(v))))} />
        </div>
      )}
      {table && !found && !!turn.id && (
        <div className="aiDo"><button type="button" className="bt" onClick={() => void reopen(turn.id!)}>{t("talkRowsAgain")}</button></div>
      )}
      {found && table!.more && <p className="aiNote">{said("talkFirstRows", { shown: num(found.length) })}</p>}
      {table?.how && <p className="aiNote"><b>{t("talkHow")}</b> {table.how}</p>}
      {turn.n != null && <Change turn={turn} />}
      {turn.gone && turn.n == null && <Ways turn={turn} />}
      {turn.asked && !reply.facts && turn.n == null && has("jobs.edit") && (
        <div className="aiDo"><button type="button" className="bt" disabled={s.phase === "waiting"} onClick={() => void asChange(turn)}>{t("talkAsChange")}</button></div>
      )}
    </>
  );
}

function Elsewhere({ turn }: { turn: Turn }) {
  const go = turn.reply?.go, fill = turn.reply?.fill;
  const timing = timingOfWords(fill?.schedule);
  // Only a table which the job saves: rows are deleted on the page it leads to.
  const saved = savedTables();
  const table = fill?.table && saved.includes(fill.table) ? fill.table : saved[0];
  const python = Object.keys(state.N).find((k) => state.N[k].t === "py");
  return (
    <>
      <OfDraft turn={turn} />
      {turn.text && <p className="aiSaid">{turn.text}</p>}
      {go === "table" && !table && <p className="aiNote">{t("talkTableLater")}</p>}
      <div className="aiDo">
        {go === "schedule" && <button type="button" className="bt" onClick={() => { openSide("step"); openSchedule(fill?.schedule); }}>{t("talkOpenSchedule")}{fill?.schedule ? " · " + (timing ? timingOf(timing as any) : fill.schedule) : ""}</button>}
        {go === "table" && !!table && <a className="bt" href={"/care?table=" + encodeURIComponent(table)}>{t("talkOpenTable") + " · " + table}</a>}
        {go === "connections" && <button type="button" className="bt" onClick={() => void openConnections("back")}>{t("talkOpenConnections")}</button>}
        {go === "code" && python && <button type="button" className="bt" onClick={() => look(python)}>{t("talkOpenCode")}</button>}
      </div>
    </>
  );
}

const END = {
  busy: "aiEndBusy", no_model: "aiEndNoModel", unreachable: "aiEndUnreachable", cut: "aiEndCut", slow: "aiEndSlow",
  failed: "aiEndFailed", refused: "aiEndRefused", changed: "aiEndChanged", outdated: "aiEndOutdated", gone: "aiEndGone", cancelled: "talkStopped", reloaded: "talkReloaded",
} as const;

function Readings({ turn }: { turn: Turn }) {
  const [shown, setShown] = useState<NonNullable<NonNullable<Turn["end"]>["readings"]>[number] | null>(null);
  return (
    <>
      <div className="aiDo">
        {turn.end!.readings!.map((x, i) => <button key={i} type="button" className="bt" disabled={s.phase === "waiting"}
          onClick={() => (x.as ? void readAs(turn, x.as) : setShown(x))}>{x.label}</button>)}
      </div>
      {shown?.answer && <p className="aiSaid">{shown.answer.text}</p>}
      {shown?.elsewhere && <Elsewhere turn={{ ...turn, text: shown.elsewhere.text ?? "", base: null, reply: shown.elsewhere }} />}
    </>
  );
}

function Ended({ turn }: { turn: Turn }) {
  const end = turn.end!, heading = t(END[end.state as keyof typeof END] ?? "aiEndFailed");
  const [used, setUsed] = useState(false);
  const last = s.turns[s.turns.length - 1] === turn;
  const calm = end.state === "cancelled" || end.state === "reloaded";
  return (
    <div className={"aiEnded" + (calm ? " calm" : "")} role={calm ? undefined : "alert"}>
      {end.why ? <p className="aiWhat">{end.why.what}</p> : <p className="aiWhat">{heading}</p>}
      {end.why ? <Why why={end.why} at={turn} /> : end.message && end.message !== heading && <p>{end.message}</p>}
      {end.gone && last && !used && (
        <div className="aiGoneWays">
          {end.gone.options.map((o: any, i: number) => <button key={i} type="button" className={"bt" + (i ? "" : " p")} onClick={() => { setUsed(true); void mend(i, turn); }}>{said(o.how === "use" ? "aiGoneUse" : "aiGoneDrop", { column: o.column })}</button>)}
          <button type="button" className="bt" onClick={() => look(end.gone.step)}>{t("aiGoneLook")}</button>
        </div>
      )}
      {!!end.suggest_sources?.length && last && (
        <div className="aiSuggestSources">
          <span className="aiMuted">{t("aiAddData")}</span>
          {end.suggest_sources.map((source: any) => (
            <button key={sourceName(source)} type="button" className="aiChip add" onClick={() => addChosen(source)}>+ {sourceName(source)}</button>
          ))}
          {!!s.chosen.length && <span className="aiChosen"><Chips /></span>}
        </div>
      )}
      {!!end.readings?.length && <Readings turn={turn} />}
      <div className="aiDo">
        {(end.connect || end.state === "no_model") && !end.why && has("connections.manage") && <button type="button" className="bt" onClick={connectAi}>{t("aiConnect")}</button>}
        {turn.asked && last && end.state !== "no_model" && !end.gone && !end.readings?.length && !end.why?.actions.some((a) => a.kind === "again") && <button type="button" className="bt" onClick={() => void again(turn)}>{t("aiAgain")}</button>}
      </div>
    </div>
  );
}

export function TurnView({ turn }: { turn: Turn }) {
  // Pressed, the sentence is in the box again.
  if (turn.who === "me") return <button type="button" className="aiMe" title={t("aiPastUse")} onClick={() => { reuse(turn.text); document.getElementById("aiText")?.focus(); }}><span className="aiOnlyHeard">{t("talkYou")} </span>{turn.text}</button>;
  if (turn.who === "mark") return <p className="aiMark">{turn.text}</p>;
  return (
    <div className="aiTurn">
      {turn.kind === "change" ? <Change turn={turn} />
        : turn.kind === "answer" ? <Answered turn={turn} />
          : turn.kind === "same" ? <><OfDraft turn={turn} /><p className="aiSaid">{turn.text}</p></>
          : turn.kind === "elsewhere" ? <Elsewhere turn={turn} />
            : turn.kind === "error" && turn.end ? <Ended turn={turn} />
              : turn.end ? <Ended turn={turn} />
                : <p className="aiSaid">{turn.text}</p>}
    </div>
  );
}
