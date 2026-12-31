// The talk with the AI at the right of the editor: what the job does while
// nothing is said yet, the turns, and the one box to write in.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { has } from "../core/can.ts";
import { fill, t } from "../core/i18n.ts";
import { state } from "../core/store.ts";
import { composing } from "../core/values.ts";
import { openConnections } from "../core/session.ts";
import { openSide } from "../editor/side.ts";
import { openSchedule } from "../editor/schedule.tsx";
import { TurnView, Waiting } from "./Cards.tsx";
import { hiddenIn } from "./model.ts";
import { askWhy, base, clearTalk, connectAi, failedStep, held, jobName, loadAbout, loadSources, numberOf, s, scope, sendMode, showSend, start, takeOff, tell, write, replaceText, reuse, savedTables } from "./session.ts";

const Spark = () => <svg className="aiSpark" viewBox="0 0 24 24" aria-hidden="true"><path d="M10 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z M18 14l1 3 3 1-3 1-1 3-1-3-3-1 3-1z" /></svg>;

function ModelPick() {
  const [open, setOpen] = useState(false);
  // The same name before and after the connections are read.
  const name = s.model!.model;
  return (
    <span className="aiModel" onKeyDown={(e) => { if (e.key === "Escape" && open) { e.stopPropagation(); e.preventDefault(); setOpen(false); } }}>
      <button type="button" aria-haspopup="true" aria-expanded={open} title={s.model!.model + " · " + s.model!.host} onClick={() => { setOpen(!open); if (!s.sources) void loadSources(); }}>{name} ▾</button>
      {open && (
        <span className="aiModels">
          {s.sources ? s.sources.connections.map((c) => (
            <button key={c.name} type="button" aria-pressed={(s.connection || s.sources!.connection) === c.name}
              onClick={() => { s.connection = c.name!; s.model = c; setOpen(false); tell(); }}>
              <b>{c.name === "environment" ? c.model : c.name}</b><small>{c.model} · {c.host}</small>
            </button>
          )) : <small role="status">{s.sourcesFailed || t("aiReading")}</small>}
          {has("connections.manage") && <button type="button" onClick={connectAi}>{t("aiConnect")}</button>}
        </span>
      )}
    </span>
  );
}

const put = (text: string) => {
  reuse(text);
  document.getElementById("aiText")?.focus();
};

/** Nothing is said yet: what this job does, what can be asked, and what the AI
 * leaves to other screens. */
/** With no AI set: how to set one, or whom to ask. */
function SetUp() {
  return (
    <div className="aiBox aiSetUp" role="status">
      <b>{t("aiNoConnection")}</b>
      {has("connections.manage") ? (
        <>
          <p>{t("talkSetUp")}</p>
          <button type="button" className="bt p" onClick={connectAi}>{t("aiConnect")}</button>
        </>
      ) : <p>{t("talkAskAdmin")}</p>}
    </div>
  );
}

function Empty() {
  const none = s.model === null, about = s.about;
  const table = savedTables()[0];
  const steps = Object.keys(state.N).length;
  return (
    <div className="aiEmpty">
      {none && <SetUp />}
      {about?.text ? (
        <>
          <p className="aiAbout">{about.text}</p>
          <p className="aiNote">{t("talkFromFile")}</p>
        </>
      ) : !steps && !none ? <p className="aiAbout">{t("talkNewJob")}</p> : null}
      {!none && (
        <div className="aiBox">
          <h3>✓ {t("talkCan")}</h3>
          {!!about?.can.length && <div className="aiChips">{about.can.map((x) => <button key={x} type="button" className="aiChip" onClick={() => put(x)}>{x}</button>)}</div>}
          <p className="aiMuted">{t("talkKinds")}</p>
        </div>
      )}
      {!none && !!about?.ask.length && (
        <div className="aiBox">
          <h3>✓ {t("talkAsk")}</h3>
          <div className="aiChips">{about.ask.map((x) => <button key={x} type="button" className="aiChip" onClick={() => put(x)}>{x}</button>)}</div>
        </div>
      )}
      <div className="aiBox aiNot">
        <h3>{t("talkNot")}</h3>
        <p><span>{t("talkNotSchedule")}</span><button type="button" className="bt" onClick={() => { openSide("step"); openSchedule(); }}>{t("talkOpenSchedule")}</button></p>
        <p><span>{t("talkNotDelete")}</span>{table && <a className="bt" href={"/care?table=" + encodeURIComponent(table)}>{t("talkOpenTable")}</a>}</p>
        <p><span>{t("talkNotCode")}</span>{has("connections.manage") && <button type="button" className="bt" onClick={() => void openConnections("back")}>{t("talkOpenConnections")}</button>}</p>
      </div>
      {!none && <p className="aiNote">{t("talkNothingYet")}</p>}
    </div>
  );
}

/** Where the next sentence goes: the whole job, one step, or the open draft. */
function Scope({ busy }: { busy: boolean }) {
  const at = scope(), from = base(), n = numberOf(s.id);
  const steps = Object.entries(state.N).filter(([, x]) => x.t !== "file" && x.t !== "db" && x.t !== "ice");
  if (at.step && !steps.some(([k]) => k === at.step)) steps.push([at.step, state.N[at.step]]);
  if (!steps.length && !s.id) return <span className="aiScope job">{Object.keys(state.N).length ? t("aiWholeJob") : t("talkNewScope")}</span>;
  const value = from ? "draft" : at.step ? "step:" + at.step : "job";
  return (
    <select className={"aiScope" + (at.step && !from ? " on" : "")} aria-label={t("talkScope")} value={value} disabled={busy}
      onChange={(e) => {
        const next = e.target.value;
        s.whole = next !== "draft";
        if (next === "job") {
          if (at.step) takeOff(at.step);
          else s.off = failedStep();
        } else if (next.startsWith("step:")) {
          s.step = next.slice(5);
          s.off = null;
          state.sel = null;
        }
        tell();
      }}>
      <option value="job">{t("aiWholeJob")}</option>
      {s.id && <option value="draft">{fill(t("talkFrom"), { n: n ?? 1 })}</option>}
      {steps.map(([key, x]) => <option key={key} value={"step:" + key}>{fill(t(key === failedStep() ? "talkFailedStep" : "talkStep"), { step: x.n })}</option>)}
    </select>
  );
}

function Composer() {
  const box = useRef<HTMLTextAreaElement>(null);
  const busy = s.phase === "waiting";
  const mode = sendMode(), at = scope();
  // What no answer could change is said here, and not asked.
  const kind = !base() && at.step && state.N[at.step].t;
  const no = !kind ? null : ["py", "collect", "split", "embed"].includes(kind) ? "aiNoStepCode"
    : at.mode === "change_step" && ["file", "db", "ice"].includes(kind) ? "aiNoStepSource" : null;
  const hidden = hiddenIn(s.text);
  const text = !!s.text.trim();
  const can = !busy && !no && !hidden.length && (text || mode === "repair" || (mode === "create" && !!s.chosen.length));
  const send = () => { if (can) void start(!text && mode === "create" ? "suggest" : mode); };
  const other = busy || base() ? null : held();
  const failed = failedStep();
  // For one who has written only a word or two: what can be asked.
  const short = !busy && !no && !!s.turns.length && text && s.text.replace(/\s/g, "").length < 6;
  useEffect(() => { if (short && !s.about) void loadAbout(); }, [short]);
  useLayoutEffect(() => {
    const element = box.current!;
    element.style.height = "auto";
    element.style.height = Math.min(element.scrollHeight, 132) + "px";
  }, [s.text]);
  const placeholder = mode === "repair" ? t("aiAskRepair") : mode === "change_step" ? t("aiAskStep") : mode === "create" ? t("aiAskNew") : t("talkWrite");
  return (
    <div className="aiCompose">
      {no && <p className="aiHeld" role="status">{t(no)} <button type="button" className="aiLink" onClick={() => takeOff(at.step!)}>{t("aiAskWhole")}</button></p>}
      {other && !no && <p className="aiHeld" role="status">{t(other === "failed" ? "aiHeldFailed" : "aiHeldStep")}</p>}
      {!!hidden.length && <p className="aiHeld" id="aiHiddenLeft" role="status">{fill(t("aiJobHiddenLeft"), { names: hidden.join(", ") })}</p>}
      {busy && text && <p className="aiHeld" role="status">{t("talkLater")}</p>}
      {s.offer !== null && (
        <div className="aiChips">
          <button type="button" className="aiChip add" title={s.offer} onClick={() => { replaceText(s.offer!); document.getElementById("aiText")?.focus(); }}>{t("talkReplaceText")}</button>
        </div>
      )}
      {short && !!s.about?.can.length && (
        <div className="aiHint aiChips">
          <span className="aiNote">{t("aiHintShort")}</span>
          {/* Said in place of the word or two which is written. */}
          {s.about.can.map((x) => <button key={x} type="button" className="aiChip" onClick={() => { replaceText(x); document.getElementById("aiText")?.focus(); }}>{x}</button>)}
        </div>
      )}
      {failed && !busy && !text && !base() && !s.turns[s.turns.length - 1]?.gone && (
        <div className="aiChips">
          <button type="button" className="aiChip add" onClick={() => void askWhy()}>{t("talkAskWhy")}</button>
        </div>
      )}
      <div className="aiInput">
        <textarea ref={box} id="aiText" rows={1} value={s.text} maxLength={2000} aria-label={t("aiRequest")} aria-invalid={hidden.length ? true : undefined} aria-describedby={hidden.length ? "aiHiddenLeft" : undefined} placeholder={placeholder}
          onChange={(e) => write(e.target.value.replace(/\n/g, " "))}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || composing(e.nativeEvent)) return;
            e.preventDefault();
            if (!e.repeat && !other) send();
          }} />
        <div className="aiUnder">
          <Scope busy={busy} />
          <span className="aiSp" />
          <button type="button" className="aiSend" aria-label={t("aiSend")} title={t("aiSend")} disabled={!can} onClick={send}>↑</button>
        </div>
      </div>
      <div className="aiFoot">
        <ModelPick />
        <span>{t(s.model!.local ? "talkHere" : "talkAway")}</span>
        <span className="aiSp" />
        {/* A new job with nothing written has this beside its chosen files. */}
        {(mode !== "create" || text) && <button type="button" className="aiLink" disabled={!!no || !!hidden.length || !(text || mode === "repair" || s.chosen.length)} onClick={() => void showSend()}>{t("aiShowSend")}</button>}
      </div>
    </div>
  );
}

export function Talk() {
  const scroll = useRef<HTMLDivElement>(null);
  const [asking, setAsking] = useState(false);
  const count = s.turns.length, waiting = s.phase === "waiting", latest = s.turns[count - 1]?.key;
  // A new turn is brought into sight; reading further up is not disturbed by
  // anything else.
  useLayoutEffect(() => {
    const element = scroll.current!;
    const show = () => {
      const last = element.querySelector<HTMLElement>(".aiTurns > :last-child");
      // A long answer is read from its beginning.
      element.scrollTop = !last ? 0 : last.offsetHeight > element.clientHeight ? last.offsetTop - 12 : element.scrollHeight;
    };
    show();
    // Once more when the box below, which grows with what it holds, has its size.
    const frame = requestAnimationFrame(show);
    return () => cancelAnimationFrame(frame);
  }, [count, latest, waiting]);
  // The box below grows as one writes: who was at the end of the talk stays
  // there, with the seconds and "멈추기" in sight.
  useEffect(() => {
    const element = scroll.current!;
    let height = element.clientHeight;
    const watch = new ResizeObserver(() => {
      if (element.scrollHeight - element.scrollTop - height < 24) element.scrollTop = element.scrollHeight;
      height = element.clientHeight;
    });
    watch.observe(element);
    return () => watch.disconnect();
  }, []);
  useEffect(() => {
    if (!count) void loadAbout();
  }, [count, jobName(), Object.keys(state.N).length]);
  useEffect(() => {
    // Opened by the button. Where it stands open by itself, the page keeps the keyboard.
    if (document.activeElement?.id === "railAi") document.getElementById("aiText")?.focus();
  }, [!!s.model]);
  const name = jobName().split("/").pop()!.replace(/\.ya?ml$/, "");
  return (
    <aside className="aiSide" id="aiTalk" aria-label={t("talkName")}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || e.defaultPrevented || composing(e.nativeEvent) || (e.target as Element).closest("dialog")) return;
        e.preventDefault();
        e.stopPropagation();
        if (asking) setAsking(false);
        else if (s.phase === "waiting") document.querySelector<HTMLButtonElement>(".aiWait button")?.click();
        else {
          openSide("step");
          document.getElementById("railAi")?.focus();
        }
      }}>
      <div className="aiTop">
        <Spark />
        <h2 title={jobName()}>AI · {name}</h2>
        {!!count && <button type="button" className="bt" aria-expanded={asking} onClick={() => setAsking(!asking)}>{t("talkNew")}</button>}
        <button type="button" className="aiShut" aria-label={t("close")} title={t("close")} onClick={() => { openSide("step"); document.getElementById("railAi")?.focus(); }}>×</button>
      </div>
      {asking && (
        <div className="aiClear" role="alertdialog" aria-label={t("talkClearAsk")}>
          <p>{t("talkClearAsk")}{s.shared && " " + t("talkShared")}</p>
          <button type="button" className="bt p" autoFocus onClick={() => { setAsking(false); void clearTalk(); }}>{t("talkClear")}</button>
          <button type="button" className="bt" onClick={() => setAsking(false)}>{t("connCancel")}</button>
        </div>
      )}
      <div className="aiScroll" ref={scroll} tabIndex={count ? 0 : undefined}>
        {count ? (
          <div className="aiTurns" role="log" aria-label={t("talkName")}>
            {!!s.trimmed && <p className="aiMark">{fill(t("talkOlder"), { n: s.trimmed })}</p>}
            {s.turns.map((turn) => <TurnView key={turn.key} turn={turn} />)}
            {waiting && <Waiting />}
          </div>
        ) : <Empty />}
      </div>
      {s.model ? <Composer /> : s.model === null && !!count && <div className="aiCompose"><SetUp /></div>}
    </aside>
  );
}
