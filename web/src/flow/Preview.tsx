// The preview window: every step and table with its rows, before a run.
import { took } from "../core/took";
import { has } from "../core/can";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { codeFiles } from "../core/code-files";
import { unwired } from "../core/graph";
import { fill, t } from "../core/i18n";
import { kindText } from "../core/kinds";
import { runDate, startRun } from "../core/run";
import { loadedText, loadModes, weekday } from "../core/runDateRules";
import { repeatedKey } from "../core/server";
import { page, reviewed, taken } from "../core/session";
import { dirty, graphKey, redraw, state } from "../core/store";
import { num } from "../core/values";
import { fileNotes, warningText } from "../canvas/words";
import { Details } from "../editor/details";
import { ChangedRows } from "./Changed";
import { DupAdd, resultParts } from "../editor/Result";
import { repair } from "../editor/RunViews";
import { useEditor } from "../editor/useEditor";
import { About } from "./About";
import { Rows } from "./Rows";
import { calculate, closed, flow, groups, HEAD, lastRun, offers, ran, show, sourceOf, stepOf, stop } from "./state";
import { alerts, columnNews, count, describe, left, stepMark, settled, waitsFor, type Alert } from "./words";

const dialog = () => document.getElementById("report") as HTMLDialogElement;
const close = () => dialog().close();
/** Where the settings of a step are, once the window is out of the way. */
const settings = (key: string, check?: any) => {
  close();
  flushSync(redraw);
  repair.step(key, check);
  // The field which is not filled, and the sentence on it.
  if (left(key)) page.focusMissing();
};

function runNow() {
  close();
  if (state.liveRun) {
    state.following = true;
    state.alert = t("jobRunning");
    return redraw();
  }
  if (flow.at !== graphKey()) {
    state.alert = t("stale");
    return redraw();
  }
  // The window has shown the current destinations and modes.
  if (state.review) reviewed();
  void startRun(false, document.getElementById("loadNow"));
}

function RunDate() {
  if (!state.runDate || !runDate.preview) return null;
  return (
    <span className="pvDate">
      <label htmlFor="rdPreviewDate">{t("rdName")}</label>{" "}
      <input id="rdPreviewDate" type="date" min="0001-01-01" max="9999-12-31" key={runDate.preview} defaultValue={runDate.preview} onChange={(e) => {
        const value = e.currentTarget.value;
        if (!value || value === runDate.preview) return;
        runDate.previewChoice = value;
        void calculate(flow.read);
      }} />{" "}
      <span className="mu" role="status">{[weekday(runDate.preview), loadedText(runDate.preview, flow.day?.previous, loadModes())].filter(Boolean).join(" · ")}</span>
    </span>
  );
}

function Bar() {
  if (!flow.shown) return null;
  const { index = 0, total = 0 } = flow.progress || {};
  return (
    <div className="pvBar" role="progressbar" aria-label={t("flowCalculating")} {...(total ? { "aria-valuemin": 0, "aria-valuemax": total, "aria-valuenow": Math.max(0, index - 1) } : {})}>
      <i style={{ width: total ? `${(Math.max(0, index - 1) / total) * 100}%` : 0 }} />
      <i className="now" style={{ width: total ? `${100 / total}%` : "100%" }} />
    </div>
  );
}

/** How much of the rows this is of, and what else can be asked for. */
function Status() {
  const { progress, shown } = flow, more = offers();
  const button = (id: string, label: string, press: () => void) => <button type="button" className="bt" id={id} onClick={press}>{label}</button>;
  if (shown) {
    const name = progress?.step ? state.N[progress.step]?.n ?? progress.step : "";
    return (
      <>
        <span id="flowState" aria-hidden="true">
          {progress?.waiting ? t("flowClearing") : name ? fill(t("flowStep"), { name, i: num(progress!.index), n: num(progress!.total) }) : t("flowCalculating")}
          {progress ? ` · ${took(Math.floor(progress.elapsed))}` : null}
        </span>
        {button("flowStop", t("flowStop"), stop)}
      </>
    );
  }
  if (flow.asking) return null;
  const again = button("flowAgain", t("flowAgain"), () => calculate(flow.scope ? flow.read : "auto"));
  if (flow.problem) return again;
  if (!flow.scope) return <><span id="flowState">{t("flowStopped")}</span>{again}</>;
  if (more.length) return (
    <>
      <span id="flowState">{flow.scope === "head" ? fill(t("flowPartOf"), { n: num(HEAD) }) : t("flowSomeWait")}</span>
      {more.includes("head") ? button("flowHead", t("flowHead"), () => calculate("head")) : null}
      {button("flowAll", t("flowFull"), () => calculate("all"))}
    </>
  );
  return <><span id="flowState">{t("flowWhole")}</span>{flow.read === "all" ? again : null}</>;
}

/** One line under the title: what to look at, and how far the calculation is. It comes and goes only as a whole. */
function Line({ said }: { said: Alert[] }) {
  const [at, setAt] = useState(0), waited = useRef(0);
  // Once it has shown the progress it stays, so that what is below does not move.
  if (flow.shown) waited.current = flow.opened;
  if (!said.length && !flow.problem && waited.current !== flow.opened && flow.scope && flow.read !== "all" && !offers().length) return null;
  const i = Math.min(at, said.length - 1), one = said[i];
  const go = (to: number) => {
    const alert = said[to];
    setAt(to);
    if (!alert.step) return;
    flushSync(() => show(alert.step!, alert.view ?? null));
    document.querySelector<HTMLElement>("#report .pvSteps [aria-pressed=true]")?.focus();
  };
  return (
    <div className={"pvLine " + (flow.problem ? "bad" : one?.tone ?? "")}>
      {flow.problem ? <span className="text error" role="alert">{flow.problem}</span> : one ? (
        <>
          <span className="text" id="previewErrors" title={one.text}><b>{fill(t("flowAlerts"), { n: num(said.length) })}</b> · {one.text}</span>
          {one.step ? <button type="button" className="bt" id="flowGo" onClick={() => go(i)}>{t(one.view ? "flowSeeRows" : "flowSeeStep")}</button> : null}
          {said.length > 1 ? (
            <span className="turn">
              <button type="button" className="bt" id="flowBefore" aria-label={t("flowBefore")} onClick={() => go((i + said.length - 1) % said.length)}>‹</button>
              {" "}{num(i + 1)}/{num(said.length)}{" "}
              <button type="button" className="bt" id="flowNext" aria-label={t("flowNext")} onClick={() => go((i + 1) % said.length)}>›</button>
            </span>
          ) : null}
        </>
      ) : null}
      <span className="how"><Status /></span>
    </div>
  );
}

function Steps() {
  const all = groups().flatMap((group) => group.keys), loose = new Set(unwired(state));
  const move = (e: React.KeyboardEvent) => {
    const now = all.indexOf(flow.step!), to = { ArrowDown: now + 1, ArrowUp: now - 1, Home: 0, End: all.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    if (!all[to]) return;
    flushSync(() => show(all[to]));
    document.querySelector<HTMLElement>("#report .pvSteps [aria-pressed=true]")?.focus();
  };
  return (
    <div className="pvSteps" role="group" aria-label={t("flowSteps")} onKeyDown={move}>
      {groups().map(({ name, keys }) => (
        <div key={name} role="group" aria-label={name}>
          <h4>{name}</h4>
          {keys.map((k) => {
            const n = state.N[k], step = stepOf(k), mark = stepMark(n, step, loose.has(k), k);
            return (
              <button key={k} type="button" data-k={k} aria-pressed={k === flow.step} title={n.n} onClick={() => show(k)}>
                <span className="l"><b>{n.n}</b> <span className="c">{flow.shown && flow.progress?.step === k ? t("flowCalculating") : count(n, step)}</span></span>
                {/* Always a second line, so that the list does not move when a mark comes or goes. */}
                <small className={mark?.tone} title={mark?.text}>{mark?.text ?? kindText(n.t)[1]}</small>
              </button>
            );
          })}
        </div>
      ))}
    </div>
  );
}

const Go = ({ to }: { to: string }) => <button type="button" className="bt" onClick={() => show(to)}>{fill(t("flowWaitsFor"), { name: state.N[to]?.n ?? to })}</button>;

/** Why there is nothing to see of a step, or what to know of it. */
function Notes({ chosen }: { chosen: string }) {
  const n = state.N[chosen], step = stepOf(chosen);
  if (!step) return null;
  const fix = <button type="button" className="bt" id="flowFix" onClick={() => settings(chosen, step.checks?.find((c) => !c.ok))}>{t("fixStep")}</button>;
  const lacks = left(chosen);
  if (lacks || step.state === "unfinished") return <p className="mu">{[lacks, t("flowUnfinished")].filter(Boolean).join(" ")} {fix}</p>;
  if (step.state === "error") {
    const columns = repeatedKey(step.error);
    return (
      <>
        <p className="error">{step.error} {step.duplicate?.table ? null : fix}
          {/* Where the table itself holds a key twice, no step before it helps: another key is needed. */}
          {step.duplicate?.table ? <>{" "}<button type="button" className="bt" id="flowKeys" onClick={() => settings(chosen)}>{t("dupKeys")}</button></>
            : columns ? <span onClickCapture={close}>{step.duplicate ? " " + fill(t("dupExtra"), { n: num(step.duplicate.extra) }) : null}<DupAdd step={chosen} columns={columns} /></span> : null}
        </p>
        {step.whole === false ? <p className="mu">{fill(t("flowHeadError"), { n: num(HEAD) })}</p> : null}
      </>
    );
  }
  if (step.state === "blocked") return <p>{n.t === "load" && step.comparison ? t("flowStopsTableNote") + " " : ""}<Go to={step.by!} /></p>;
  if (step.state === "deferred")
    return (
      <p className="mu">
        {waitsFor(step.why)}{" "}
        {offers().includes("all") && !settled(step.why) ? <button type="button" className="bt" disabled={!!flow.asking} onClick={() => calculate("all")}>{t("flowFull")}</button> : null}
      </p>
    );
  const notes: string[] = [];
  if (step.partner === "cut" && !step.whole) notes.push(t("flowPartnerCut"));
  if (step.columns_only) notes.push(t("flowHeadValues"));
  if (!step.whole && n.t === "file" && n.c[1][1] === "true") notes.push(t("flowHeadLoaded"));
  if (unwired(state).includes(chosen)) notes.push(fill(t("unwiredOnly"), { name: n.n }));
  if (n.t === "load" && step.comparison?.totals && step.comparison.before && step.comparison.scope !== "append") notes.push(t("flowNoKey"));
  // The line at the top has no room for a query or a command, so they are here in full.
  const emptied = (step.account?.warnings || []).filter((w: any) => w.kind === "emptied").map((w: any) => warningText(step.account, w));
  return (
    <>
      {[...emptied, ...fileNotes(step.account, chosen)].map((note) => <p key={note} className="warn">⚠ {note}</p>)}
      {notes.length ? <p className="mu">{notes.join(" ")}</p> : null}
    </>
  );
}

/** What a step says beside its rows and the list. */
const beside = (key: string) => {
  const step = stepOf(key)!, a = step.account || {}, inputs = a.inputs || {};
  return { ...step, documents: undefined, account: {
    renamed: a.renamed, embedded: a.embedded, skipped: a.skipped, anew: a.anew,
    // The others have rows of their own to see.
    unmatched_left: step.views && "unmatched_left" in step.views ? 0 : a.unmatched_left,
    unmatched_right: step.views && "unmatched_right" in step.views ? 0 : a.unmatched_right, inputs: Object.keys(inputs).length > 1 ? inputs : {},
  } };
};

function Step({ chosen }: { chosen: string }) {
  const n = state.N[chosen], step = stepOf(chosen), load = n.t === "load";
  // Of a table which waits for all of the rows, those which would come are shown as far as they are known.
  const source = load && step?.state === "deferred" && !step.views ? sourceOf(chosen) : undefined;
  const from = source !== undefined && stepOf(source)?.views ? source : chosen;
  // Of what a table refuses, no change is claimed.
  const refused = load && step?.state === "error";
  const found = Object.fromEntries(Object.entries(stepOf(from)?.views || {}).filter(([v]) => !refused || v === "failed"));
  const both = Object.keys(found).filter((v) => v.startsWith("unmatched")).length > 1;
  const names: Record<string, string> = {
    rows: t(n.t === "filt" || n.t === "dd" ? "flowKept" : n.t === "chk" ? "flowChecked" : from !== chosen ? "flowIncomingPart" : "flowAll"),
    removed: t("flowLeftOut"), failed: t("flowFailedRows"), changes: t("flowChanges"), same: t("flowSame"), incoming: t("incoming"),
    unmatched_left: t("flowAlone") + (both ? " · " + t("flowLeft") : ""), unmatched_right: t("flowAlone") + (both ? " · " + t("flowRight") : ""),
  };
  const views: [string, string][] = Object.keys(found).filter((v) => names[v] && (from === chosen || v === "rows"))
    .map((v) => [v, names[v] + (found[v] === null ? "" : " " + num(found[v]))]);
  const Documents = resultParts.Documents;
  if (load && (step?.documents || step?.unreadable?.length)) views.push(["documents", t("flowDocuments")]);
  if (load && (refused ? Object.keys(step.differences || {}).length || step.files : step?.comparison || step?.files)) views.push(["about", t("flowAbout")]);
  const shown = views.some(([v]) => v === flow.view) ? flow.view! : views[0]?.[0];
  const label = views.find(([v]) => v === shown)?.[1];
  return (
    <section className="pvStep" aria-label={n.n}>
      <h3>{n.n}</h3>
      <p className="mu does">{describe(chosen)}</p>
      <Notes chosen={chosen} />
      {load && step?.incremental && step.state !== "error" ? <ChangedRows step={step} upsert={n.c[1][1] === "upsert"} /> : null}
      {load && step?.state === "ok" && columnNews(step) ? <p className="warn ncSay">{columnNews(step)}</p> : null}
      {step && !load ? <div className="pvFacts"><Details r={beside(chosen)} /></div> : null}
      {views.length ? (
        <div className="pvViews" role="group" aria-label={t("flowViews")}>
          {views.map(([v, text]) => <button key={v} type="button" className="bt" data-view={v} aria-pressed={v === shown} onClick={() => show(chosen, v)}>{text}</button>)}
        </div>
      ) : null}
      {shown === "about" ? <About step={step!} />
        : shown === "documents" ? <div className="pvAbout">{Documents ? <Documents view={"preview " + n.c[0][1]} record={step} id="previewDocuments" /> : null}</div>
        : shown ? <Rows key={from + " " + shown} step={from} view={shown} name={`${n.n} · ${label}`} /> : null}
    </section>
  );
}

export function PreviewWindow() {
  const s = useEditor(), ref = useRef<HTMLDialogElement>(null);
  // Until the figures are there or late, nothing is drawn which they would move.
  const ready = !!flow.scope || flow.shown || !!flow.problem || !flow.asking;
  useEffect(() => {
    if (flow.open && !ref.current!.open) ref.current!.showModal();
  }, [flow.opened]);
  useEffect(() => {
    if (flow.open && ready) ref.current!.querySelector<HTMLElement>(".pvSteps [aria-pressed=true]")?.focus();
  }, [flow.opened, ready]);
  useEffect(() => {
    ref.current!.querySelector(".pvSteps [aria-pressed=true]")?.scrollIntoView({ block: "nearest" });
  }, [flow.step]);
  useEffect(ran, [lastRun()]);
  const said = flow.open ? alerts() : [], bad = said.some((alert) => alert.tone === "bad");
  return (
    <dialog id="report" ref={ref} aria-labelledby="previewTitle" aria-busy={!!flow.asking} onClose={() => {
      if (ref.current!.open) return; // It was opened again meanwhile.
      closed();
      if (document.activeElement === document.body) document.getElementById("verify")?.focus();
    }}>
      {flow.open ? (
        <>
          <header className="pvHead">
            <h2 id="previewTitle">{t("preview")}</h2>
            <span className="pvChip">{t("notLoaded")}</span>
            <RunDate />
            <span className="sp" />
            <small id="readAgain" className="mu">{t("readAgain")}</small>
            <button type="button" className="bt" id="closeReport" onClick={close}>{t("close")}</button>
            <button type="button" className="bt p" id="loadNow" hidden={!has("jobs.run")} aria-describedby="readAgain" disabled={!ready || bad || s.busy || taken() || !Object.keys(s.N).length} onClick={runNow}>{t(dirty() ? "saveRun" : "run")}</button>
            <Bar />
          </header>
          {s.review ? <p id="previewReload" className="warn">{t("fileReloaded")}</p> : null}
          {codeFiles.dirty() ? <p id="previewUnsavedCode" className="warn">{t("pyUsesSaved")}</p> : null}
          {ready ? <Line said={said} /> : null}
          <div className="pvBody">
            {ready ? <><Steps />{flow.step && s.N[flow.step] ? <Step chosen={flow.step} /> : null}</> : null}
          </div>
          <p id="flowSaid" role="status">{flow.said}</p>
        </>
      ) : null}
    </dialog>
  );
}
