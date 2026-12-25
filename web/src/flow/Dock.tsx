// The panel under the graph: the rows of the chosen step before a run.
import { useEffect, useRef, useState } from "react";
import { marksOf } from "../canvas/marks";
import { fill, t } from "../core/i18n";
import { read as recall, write as remember } from "../core/kept-in-browser";
import { runDate } from "../core/run";
import * as rd from "../core/runDateRules";
import { redraw, selectStep, state } from "../core/store";
import { num } from "../core/values";
import { preview } from "../editor/Reports";
import { useEditor } from "../editor/useEditor";
import { Rows } from "./Rows";
import { calculate, flow, HEAD, isOld, nextAction, press, sourceOf, stepOf, stop } from "./state";
import { stepMark, waitsFor } from "./words";

const LOW = 120, FOLDED = 40;

/** The button beside Run: it always does the one thing which comes next. */
export function PreviewButton({ blocked }: { blocked: boolean }) {
  useEditor();
  const next = nextAction();
  const words = { preview: t("preview"), head: t("flowHead"), all: t("flowFull"), again: t("flowAgain"), stop: t("flowStop") };
  return (
    <button className="bt" id="verify" data-does={next} disabled={blocked} onClick={press}>
      {words[next]}
      {/* As wide as the longest, so that Run does not move. */}
      <span className="widest" aria-hidden="true">{Object.values(words).map((w) => <i key={w}>{w}</i>)}</span>
    </button>
  );
}

function Status() {
  const { progress, shown, scope } = flow;
  if (shown) {
    const name = progress?.step ? state.N[progress.step]?.n ?? progress.step : "";
    return (
      <span id="flowState" aria-hidden="true">
        {progress?.waiting ? t("flowClearing") : name ? fill(t("flowStep"), { name, i: num(progress!.index), n: num(progress!.total) }) : t("flowCalculating")}
        {progress ? <span className="secs"> · {fill(t("flowSeconds"), { n: num(Math.floor(progress.elapsed)) })}</span> : null}
      </span>
    );
  }
  return <span id="flowState">{!scope ? "" : scope === "head" ? fill(t("flowPartOf"), { n: num(HEAD) }) : t("flowWhole")}</span>;
}

function Bar() {
  if (!flow.shown) return null;
  const { index = 0, total = 0 } = flow.progress || {};
  return (
    <div className="flowBar" role="progressbar" aria-label={t("flowCalculating")} {...(total ? { "aria-valuemin": 0, "aria-valuemax": total, "aria-valuenow": Math.max(0, index - 1) } : {})}>
      <i style={{ width: total ? `${((index - 1) / total) * 100}%` : 0 }} />
      <i className="now" style={{ width: total ? `${100 / total}%` : "100%" }} />
    </div>
  );
}

const Go = ({ to }: { to: string }) => <button type="button" className="bt" onClick={() => selectStep(to, true)}>{fill(t("flowWaitsFor"), { name: state.N[to]?.n ?? to })}</button>;

/** Why there are no rows to show, or what to know of them. */
function Notes({ chosen, source }: { chosen: string; source: string }) {
  const step = stepOf(source), notes: React.ReactNode[] = [];
  if (!step) return null;
  if (step.state === "error")
    return (
      <>
        {source !== chosen && <p><Go to={source} /></p>}
        <p className="error">{step.error}</p>
        {step.whole === false && <p className="mu">{fill(t("flowHeadError"), { n: num(HEAD) })}</p>}
      </>
    );
  if (step.state === "blocked") return <p><Go to={step.by!} /></p>;
  if (step.state === "unfinished") return source === chosen ? <p className="mu">{t("flowUnfinished")}</p> : <p><Go to={source} /></p>;
  if (step.state === "deferred") return <p className="mu">{waitsFor(step.why)}</p>;
  if (isOld(source)) notes.push(t("flowOldRows"));
  if (source !== chosen) notes.push(t(step.whole ? "flowBeforeTablesNote" : "flowAfterFull"));
  if (step.partner === "cut" && !step.whole) notes.push(t("flowPartnerCut"));
  if (step.columns_only) notes.push(t("flowHeadValues"));
  if (!step.whole && state.N[source].read) notes.push(t("flowHeadLoaded"));
  return notes.length ? <p className="mu">{notes.join(" ")}</p> : null;
}

const names: Record<string, () => string> = {
  rows: () => t("dockResult"), removed: () => t("dockRemoved"),
  unmatched_left: () => t("dockUnmatched"), unmatched_right: () => t("dockUnmatched"),
};

export function Dock() {
  const s = useEditor();
  const [tall, setTall] = useState(() => Number(recall("localStorage", "icebrewerDock")) || 0);
  const [folded, setFolded] = useState(() => recall("localStorage", "icebrewerDockFolded") === "1");
  const [picked, setPicked] = useState<{ step: string; view: string } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const on = s.flowing && !s.localRun && !s.liveRun;
  // With nothing chosen, what needs a look comes first.
  useEffect(() => {
    if (!on || !flow.seen || state.sel !== null || state.es !== null) return;
    const marks = marksOf(state), tones = ["bad", "caution"];
    const first = tones.map((tone) => Object.keys(marks).find((k) => marks[k].tone === tone)).find(Boolean) ?? Object.keys(state.N).at(-1);
    if (first) selectStep(first, true);
  }, [on, flow.seen]);
  if (!on) return null;

  const room = () => (box.current?.parentElement?.clientHeight || 600);
  const height = tall || Math.min(280, Math.round(innerHeight * 0.35));
  const resize = (to: number) => {
    const next = Math.round(Math.max(LOW, Math.min(room() * 0.7, to)));
    setTall(next);
    remember("localStorage", "icebrewerDock", String(next));
  };
  const chosen = s.sel, n = chosen === null ? undefined : s.N[chosen];
  const source = chosen === null || !n ? undefined : sourceOf(chosen);
  const step = source === undefined ? undefined : stepOf(source);
  const mark = chosen === null ? undefined : marksOf(s)[chosen];
  // While all rows are calculated, those of the last answer stay.
  const views = (source !== undefined && flow.steps[source]?.state === "ok" && flow.steps[source].views) || [];
  const alone = views.find((v) => v.startsWith("unmatched"));
  const wanted = picked && picked.step === source ? picked.view : source === chosen && alone && n && stepMark(n, step!)?.tone === "caution" ? alone : "rows";
  const shown = views.includes(wanted) ? wanted : "rows";
  const both = views.filter((v) => v.startsWith("unmatched")).length > 1;
  const label = (v: string) => names[v]() + (both && v.startsWith("unmatched") ? " · " + t(v === "unmatched_left" ? "dockLeft" : "dockRight") : "");
  const next = nextAction();
  return (
    <section id="dock" ref={box} className={folded ? "folded" : ""} style={{ height: folded ? FOLDED : height }} aria-label={t("preview")}>
      {!folded && (
        <div className="dockGrip" role="separator" aria-orientation="horizontal" aria-label={t("dockResize")} tabIndex={0}
          aria-valuemin={LOW} aria-valuemax={Math.round(room() * 0.7)} aria-valuenow={height}
          onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
          onPointerMove={(e) => e.currentTarget.hasPointerCapture(e.pointerId) && resize(box.current!.getBoundingClientRect().bottom - e.clientY)}
          onKeyDown={(e) => {
            if (!["ArrowUp", "ArrowDown"].includes(e.key)) return;
            e.preventDefault();
            resize(height + (e.key === "ArrowUp" ? 24 : -24));
          }} />
      )}
      <Bar />
      <div className="dockHead">
        <b title={n?.n}>{n?.n ?? t("preview")}</b>
        {mark?.text && <span className={"mark " + mark.tone} title={mark.label}>{mark.text}</span>}
        <span className="sp" />
        <Status />
        {s.runDate && runDate.preview ? (
          <label className="dockDate">{t("rdName")}{" "}
            <input id="flowDate" type="date" min="0001-01-01" max="9999-12-31" key={runDate.preview} defaultValue={runDate.preview} title={rd.weekday(runDate.preview)} onChange={(e) => {
              const value = e.currentTarget.value;
              if (!value || value === runDate.preview) return;
              runDate.previewChoice = value;
              void calculate(flow.read);
            }} />
          </label>
        ) : null}
        {next === "head" && <button type="button" className="bt" id="flowAll" disabled={s.busy} onClick={() => calculate("all")}>{t("flowFull")}</button>}
        <button type="button" className="bt" id="flowDetails" disabled={s.busy || !!s.rawConflict} title={t("flowDetailsNote")} onClick={() => { void stop(); preview(); }}>{t("flowDetails")}</button>
        <button type="button" className="bt" id="dockFold" aria-expanded={!folded} onClick={() => {
          remember("localStorage", "icebrewerDockFolded", folded ? "0" : "1");
          setFolded(!folded);
        }}>{t(folded ? "dockUnfold" : "dockFold")}</button>
      </div>
      <p id="flowSaid" role="status">{flow.said}</p>
      {!folded && (
        <div className="dockBody">
          {flow.problem && <p className="error">{flow.problem}</p>}
          {views.length > 1 && (
            <div className="tabs" role="tablist" onKeyDown={(e) => {
              const by = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
              if (!by) return;
              const all = [...e.currentTarget.querySelectorAll<HTMLElement>("[role=tab]")];
              const to = all[(all.indexOf(e.target as HTMLElement) + by + all.length) % all.length];
              to.click();
              to.focus();
            }}>
              {views.map((v) => <button key={v} role="tab" data-view={v} aria-selected={v === shown} tabIndex={v === shown ? 0 : -1} onClick={() => setPicked({ step: source!, view: v })}>{label(v)}</button>)}
            </div>
          )}
          {n && source === undefined ? <p className="mu">{t("needsInput")}</p> : null}
          {source !== undefined && <Notes chosen={chosen!} source={source} />}
          {source !== undefined && views.length ? <Rows key={source + " " + shown} step={source} view={shown} old={isOld(source) || step?.state !== "ok"} name={`${s.N[source].n} · ${label(shown)}`} /> : null}
        </div>
      )}
    </section>
  );
}
