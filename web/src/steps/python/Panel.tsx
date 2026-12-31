// The Python step: its code file, what it is given, trying it and the switch
// which lets code run at all. The same elements serve the settings panel and the
// wide screen, so the text, the caret and undo stay.
import { loadsFrom } from "../../core/fold";
import { has } from "../../core/can";
import { codeFiles } from "../../core/code-files";
import { CodeName, ColumnSearch, exactType, RunFace, StepIcon } from "../../code/parts";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { CodeArea, insertText, place, reveal, showLine } from "../../code/CodeArea";
import { FunctionHelp } from "../../code/FunctionHelp";
import { helpFor } from "../../code/help";
import { inputs, parentsOf, signatureOf } from "../../code/inputs";
import { keepTab, Strip, useWideFrame } from "../../code/wide";
import { fill, t } from "../../core/i18n";
import { edit, emit, fitModes, redraw, state, stepId } from "../../core/store";
import { jobPath } from "../../core/session";
import { composing, num, typeName } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { Failure, RunTables } from "./Failure";
import { AddInput, DropInput } from "../../code/AddInput";
import { pythonUses } from "../../code/uses";
import { PositionCard, positionOf } from "../collect/Position";
import { CollectResult } from "../collect/Result";
import { Connections, Outputs } from "../collect/Side";
import { starterCode, untouched, type Example } from "../collect/logic";
import { codeFacts } from "../../core/feed";
import { ParentStep } from "../../ui/ParentStep";
import { StepButton, StepNote } from "../../ui/StepParts";
import { AllowButtons, Result, Consent, offersAllow } from "./Views";
import { accept, columnCode, indent, numberFrom, shift, shown, template, wantsList, type Setting, parameterName, withParameter } from "./logic";
import { keep, allowRefused, buffers, bufferOf, change, consent, dirty, python, read, reload, run, save, stop, tries, lastRun, type Column, type Outcome, type Spec } from "./state";

type Item = { name: string; kind: string; type?: string; table?: string; signature?: string; help?: string; owner?: string };
type List = { items: Item[]; prefix: number; active: number; text: string; caret: number };
export type Table = { step: string; title: string; name: string; columns?: Column[] };

// The wide view and the sample stay as left until another Python step is opened.
const kept = { step: -1, big: false, whole: false };

export function PythonStep({ step, n }: PanelProps) {
  const area = useRef<HTMLTextAreaElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const id = stepId(n);
  if (kept.step !== id) Object.assign(kept, { step: id, big: false, whole: false });
  const collect = n.t === "collect";
  const [big, setBig] = useState(kept.big);
  const [whole, setWhole] = useState(kept.whole);
  useEffect(() => void Object.assign(kept, { big, whole }), [big, whole]);
  useWideFrame(box, big);

  // Without it the code is read, and nothing of it is tried, allowed or written.
  const writes = has("python.write");
  const code = n.c[0][1].trim();
  const parents = parentsOf(step);
  const buffer = code ? bufferOf(code, () => (collect ? starterCode(n.conns ?? []) : template(parentsOf(step)))) : undefined;
  const text = buffer?.text ?? "";
  const allowed = consent();
  const tried = tries.get(step);
  // A file which other jobs use too names them, so that it is not changed unawares.
  // The page knows the open job by its address or, opened with a file, by its draft.
  const here = jobPath().replace(/^.*[\/]/, "").replace(/\.ya?ml$/i, "");
  const others = (allowed?.users?.[code] ?? []).map((name) => name.replace(/\.ya?ml$/i, "")).filter((name) => name !== here);
  const usedBy = others.length ? <p className="pyUsers">{fill(t("pyUsers"), { jobs: others.join(", ") })}</p> : null;
  const signature = JSON.stringify([code, text, n.settings ?? {}, signatureOf(step), whole, n.conns, n.tables]);

  // What the function takes, read from the text without running it.
  useEffect(() => {
    const conns = JSON.stringify(n.conns ?? []);
    if (!buffer?.loaded || (buffer.specFor === text && (!collect || buffer.specConns === conns))) return;
    const timer = setTimeout(async () => {
      const spec = await python<Spec & { lost?: boolean }>({ op: "inspect", code, text, ...(collect && { collect: true, connections: n.conns ?? [] }) });
      // Without an answer the next change, or the next opening, asks again.
      if (buffer.text !== text) return;
      Object.assign(buffer, spec.lost ? { lostFor: text } : { spec, specFor: text, specConns: conns });
      if (collect && !spec.lost) {
        codeFacts.set(code, { text, position: spec.position });
        fitModes();
      }
      redraw();
    }, buffer.spec ? 400 : 0);
    return () => clearTimeout(timer);
  }, [buffer, buffer?.loaded, text, n.conns?.join()]);
  const spec = buffer?.spec;

  // Code which is still as it started takes what is chosen; written code is left.
  const conns = (n.conns ?? []).join();
  const taken = useRef({ id, conns });
  const example = collect && buffer?.loaded ? untouched(buffer.text) : undefined;
  const writeCode = (next: string) => {
    if (!buffer || buffer.text === next) return;
    buffer.text = next;
    buffer.touched = true;
    keep(buffer);
    emit("typed");
    redraw();
  };
  useEffect(() => {
    const changed = taken.current.id === id && taken.current.conns !== conns;
    taken.current = { id, conns };
    if (changed && writes && !others.length && example !== undefined) writeCode(starterCode(n.conns ?? [], example));
  }, [id, conns]);
  const offered = writes && !others.length && example !== undefined && !!n.conns?.length
    ? { chosen: example, pick: (next: Example | null) => writeCode(starterCode(n.conns ?? [], next)) } : undefined;

  const answer = inputs(step);
  const tables: Table[] = parents.map((key, i) => ({
    step: key,
    title: state.N[key].n,
    // The name the code knows the table by.
    name: spec?.inputs?.[i] ?? key,
    columns: answer.data?.inputs?.find((x) => x.step === key)?.columns ?? tried?.data?.inputs?.find((x) => x.name === key)?.columns,
  }));

  /** Why the code does not let a table go, "" where it does, or null while it is still being read. */
  const kept_ = (input: string) => () => {
    if (!code) return "";
    const read = !!buffer?.loaded && buffer.specFor === buffer.text;
    if (!read && !buffer?.problem && buffer?.lostFor !== buffer?.text) return null;
    if (!buffer?.loaded || !spec || spec.error || buffer.specFor !== buffer.text) return t("codeKeepUnread");
    const used = pythonUses(buffer.text, parents, spec.inputs ?? [], input, parameterName(input, []));
    return used && t("codeKeepUsed", { name: used });
  };

  // ---- the list of what may follow ----
  const [list, setList] = useState<List | null>(null);
  const open = useRef<List | null>(null);
  const asked = useRef({ number: 0, timer: undefined as ReturnType<typeof setTimeout> | undefined, composing: false });
  const show = (next: List | null) => {
    open.current = next;
    flushSync(() => setList(next));
  };
  const hide = () => {
    asked.current.number++;
    clearTimeout(asked.current.timer);
    if (open.current) show(null);
  };
  useEffect(() => () => clearTimeout(asked.current.timer), []);
  function offer(forced: boolean) {
    hide();
    if (!writes) return;
    const field = area.current!;
    const caret = field.selectionStart, value = field.value;
    if (caret !== field.selectionEnd || (!forced && !wantsList(value.slice(0, caret)))) return;
    const number = asked.current.number;
    asked.current.timer = setTimeout(async () => {
      const lines = value.slice(0, caret).split("\n");
      const found = await python<{ items?: Item[]; prefix?: number }>({
        op: "complete",
        text: value,
        line: lines.length,
        column: lines.at(-1)!.length,
        inputs: tables.map((x) => ({ name: x.name, columns: x.columns ?? [] })),
      });
      // A late answer, or one which would land in a syllable being written, is left.
      if (number !== asked.current.number || asked.current.composing || document.activeElement !== field || field.value !== value || field.selectionStart !== caret) return;
      const items = found.items ?? [];
      // Nothing to offer for a word which is already written out.
      if (!items.length || (!forced && items.length === 1 && value.slice(0, caret).endsWith(items[0].name))) return;
      show({ items, prefix: found.prefix ?? 0, active: 0, text: value, caret });
    }, forced ? 0 : 150);
  }
  function take(at: number) {
    const now = open.current!, field = area.current!;
    hide();
    if (field.value !== now.text) return;
    const put = accept(now.text, now.caret, now.prefix, now.items[at]);
    insertText(field, put.insert, put.start, put.end);
    if (put.back) field.setSelectionRange(field.selectionStart - put.back, field.selectionStart - put.back);
  }
  useLayoutEffect(() => {
    const field = area.current;
    if (!field) return;
    field.setAttribute("aria-expanded", String(!!list));
    if (!list) return field.removeAttribute("aria-activedescendant");
    field.setAttribute("aria-activedescendant", "pyOption" + list.active);
    const pop = box.current!.querySelector<HTMLElement>(".sqlPop")!;
    pop.querySelectorAll("[role=option]")[list.active]?.scrollIntoView({ block: "nearest" });
  }, [list]);
  useLayoutEffect(() => {
    if (!list) return;
    const pop = box.current!.querySelector<HTMLElement>(".sqlPop")!, frame = pop.parentElement!;
    const at = place(area.current!, list.caret - list.prefix, frame);
    const below = frame.clientHeight - at.top;
    // Above the line where there is no room below it.
    pop.style.top = (big && below < pop.offsetHeight && at.top > pop.offsetHeight + 30 ? at.top - pop.offsetHeight - 30 : at.top) + "px";
    pop.style.left = Math.max(0, Math.min(at.left, frame.clientWidth - pop.offsetWidth)) + "px";
  }, [list?.items]);

  const focus = (name: string) => box.current!.querySelector<HTMLElement>(`[data-f="${name}"]`)?.focus({ preventScroll: true });
  function size(next: boolean, refocus = true) {
    hide();
    if (area.current) area.current.style.height = "";
    flushSync(() => setBig(next));
    if (!refocus || !area.current) return;
    area.current.focus({ preventScroll: true });
    reveal(area.current);
  }
  const ready = !!buffer?.loaded && (collect || parents.length > 0) && !!allowed?.enabled;
  const running = !!tried?.running;
  const start = () => {
    hide();
    if (writes && ready) void run(step, buffer!, signature, collect || whole ? null : 1000);
  };
  const current = tried?.signature === signature;
  const toAllow = allowed?.files?.filter((f) => !f.approved).length || 1;
  // What both buttons of a refused try do: the second goes on to the result.
  const allowing = buffer && {
    allow: () => void allowRefused(step, buffer),
    then: () => void allowRefused(step, buffer).then(() => {
      if (!buffer.problem) void run(step, buffer, signature, collect || whole ? null : 1000);
    }),
  };
  const data = tried?.data;
  // An error without details, such as a wrong count of inputs, is shown as said.
  const ran: Outcome | undefined = state.S[step] === "failed" && n.error
    ? { ...(n.record as { python?: Outcome } | undefined)?.python, error: n.error }
    : undefined;
  // A run which failed after the last try is what there is to tell.
  const fromRun = ran && (!tried || (!tried.running && tried.after !== lastRun(step)));
  // A line of another file of the project is not marked here.
  const inThisFile = (failed?: Outcome) => !!failed?.error && (failed.error_file ? failed.error_file === failed.file : !failed.file || failed.error.includes(failed.file));
  const marked = fromRun ? (buffer && !dirty(buffer) ? ran : undefined) : current && !running ? data : undefined;
  const errorLine = inThisFile(marked) ? marked!.line : undefined;

  const write = buffer?.loaded ? (
    <CodeArea text={text} language="python" wide={big} errorLine={errorLine}>
      <textarea
        ref={area}
        key={code}
        readOnly={!writes}
        data-f="pyStep:code"
        aria-label={t("pyCode")}
        wrap="off"
        spellCheck={false}
        autoCapitalize="off"
        autoComplete="off"
        aria-autocomplete="list"
        aria-controls="pyStepOptions"
        value={text}
        onInput={(e) => {
          const was = dirty(buffer);
          buffer.text = e.currentTarget.value;
          buffer.touched = true;
          keep(buffer);
          if (dirty(buffer) !== was) {
            codeFiles.version++;
            emit("typed");
          }
          redraw();
          if (!asked.current.composing) offer(false);
        }}
        onCompositionStart={() => {
          asked.current.composing = true;
          hide();
        }}
        onCompositionEnd={() => {
          asked.current.composing = false;
          setTimeout(() => area.current && offer(false));
        }}
        onBlur={hide}
        onPointerDown={hide}
        onScroll={hide}
        onKeyDown={(e) => {
          const command = e.metaKey || e.ctrlKey;
          if (e.key === "Enter" && command) {
            e.preventDefault();
            // A syllable still being composed is in the text on the next turn.
            setTimeout(start);
            return;
          }
          // The job's save, which this reaches too, writes the code; where it cannot
          // be pressed, the code is written alone.
          if (command && e.key.toLowerCase() === "s") {
            if ((document.getElementById("save") as HTMLButtonElement | null)?.disabled !== false) void save(buffer);
            return;
          }
          if (composing(e.nativeEvent)) return;
          if (e.key === " " && e.ctrlKey) {
            e.preventDefault();
            offer(true);
            return;
          }
          if (command || e.altKey) return;
          const field = e.currentTarget, list = open.current;
          if (list && (e.key === "ArrowDown" || e.key === "ArrowUp")) show({ ...list, active: (list.active + (e.key === "ArrowDown" ? 1 : -1) + list.items.length) % list.items.length });
          else if (list && (e.key === "Enter" || e.key === "Tab") && !e.shiftKey) take(list.active);
          else if (list && e.key === "Escape") hide();
          else if (e.key === "Enter" && !e.shiftKey) {
            hide();
            insertText(field, "\n" + indent(field.value.slice(0, field.selectionStart)));
          } else if (e.key === "Tab" && big) {
            hide();
            const { selectionStart: from, selectionEnd: to, value } = field;
            if (from === to && !e.shiftKey) insertText(field, " ".repeat(4 - ((from - value.lastIndexOf("\n", from - 1) - 1) % 4)));
            else {
              const moved = shift(value, from, to, e.shiftKey);
              if (value.slice(moved.from, moved.to) === moved.insert) return e.preventDefault();
              insertText(field, moved.insert, moved.from, moved.to);
              field.setSelectionRange(moved.start, moved.end);
            }
          } else {
            if (["ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"].includes(e.key)) hide();
            return;
          }
          e.preventDefault();
          e.stopPropagation();
        }}
      />
    </CodeArea>
  ) : !code ? (
    <StepNote>{t("pyNoFile")}</StepNote>
  ) : buffer?.problem ? null : (
    <StepNote>{t("fieldReading")}</StepNote>
  );

  // A table which run has no parameter for yet: the line is shown before it changes.
  const more = (() => {
    if (!buffer?.loaded || !spec?.inputs || spec.error || spec.any_inputs || buffer.specFor !== buffer.text) return;
    const next = parents[spec.inputs.length];
    if (!next) return;
    const fix = withParameter(buffer.text, spec.inputs, parameterName(next, spec.inputs));
    return fix && { step: next, fix };
  })();
  const named = tables.map((x) => ({ step: x.step, name: x.name, columns: (x.columns ?? []).map((c) => c.name) }));
  // What the last run said of this step, where it failed here.
  const active = list?.items[list.active];
  const activeHelp = active && helpFor(active.owner, active.name);
  // Where a run has left something behind, how far it read comes first.
  const seen = collect && !big ? positionOf(step) : undefined;
  const above = !!seen && !seen.error && seen.state !== "not_run";
  const position = collect && !big && <PositionCard step={step} takes={spec?.position} appends={Object.keys(state.N).some((k) => (state.N[k].t === "collect" || !!state.N[k].incremental) && loadsFrom(state.N, state.E, k).some((to) => state.N[to].c[1][1] === "append"))} />;
  // A name which says the kind already is not followed by it.
  const kindSaid = collect ? t("apiCode") : t("codePython");
  return (
    <>
      {collect ? n.n === kindSaid ? null : <p className="mu colKind">{kindSaid}</p> : <div className="fs"><ParentStep step={step} needed={1} /></div>}
      {above && position}
      <FilePath key={id + " " + code} label={collect ? t("colFile") : undefined} value={code} onChange={(value) => edit(() => void (n.c[0][1] = value))} />
      {usedBy}
      <div
        ref={box}
        className={"sqlStep pyStep" + (collect ? " colStep" : "") + (big ? " sqlBig" : "")}
        role={big ? "dialog" : undefined}
        aria-label={big ? t("pyDialog") : undefined}
        onKeyDown={(e) => {
          if (!big || composing(e.nativeEvent)) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            size(false, false);
            focus("pyStep:size");
          } else keepTab(e, box.current!);
        }}
      >
        {big && (
          <Strip step={step} failedLine={errorLine} rows={current && !fromRun && !data?.error && !data?.partial ? data?.row_count : undefined}>
            <button type="button" className="bt codeBack" data-f="pyStep:size" aria-expanded onClick={() => size(false)}>
              {t("codeBack")}
            </button>
          </Strip>
        )}
        <div className="sqlHead">
          {big && (
            <span className="codeTitle">
              <StepIcon step={step} />
              <b title={n.n}>{n.n}</b>{n.n === kindSaid ? null : <> <span className="mu">{kindSaid}</span></>}
            </span>
          )}
          {writes && !collect && <span className="pySample" role="group" aria-label={t("pySample")}>
            {[false, true].map((all) => (
              <button key={String(all)} type="button" data-f={all ? "pyStep:all" : "pyStep:first"} aria-pressed={whole === all} onClick={() => setWhole(all)}>
                {all ? t("pyAllRows") : t("pyFirstRows")}
              </button>
            ))}
          </span>}
          {!writes ? null : running ? (
            <button type="button" className="bt" data-f="pyStep:stop" onClick={() => stop(step)}>
              {t("pyStop")}
            </button>
          ) : (
            <button type="button" className={big ? "bt p" : "bt"} data-f="pyStep:run" disabled={!ready} onClick={() => {
              // What a collect step gives has its place beside the code.
              if (collect && !big) size(true, false);
              start();
            }}>
              <RunFace />
            </button>
          )}
          {!big && (
            <button type="button" className={collect ? "bt p" : "bt"} data-f="pyStep:size" aria-expanded={false} onClick={() => size(true)}>
              {t("sqlStepBigger")}
            </button>
          )}
        </div>
        <div className="sqlBody">
          <div className="sqlColumns">
            {collect ? <><Outputs step={step} /><Connections step={step} example={offered} /></> : <Tables big={big} kept={kept_} on={list?.items[list.active]} step={step} tables={tables} loading={answer.loading} deferred={answer.data?.deferred} error={answer.data?.error}
              put={(name) => {
                const field = area.current;
                if (field) insertText(field, columnCode(field.value.slice(0, field.selectionStart), name));
              }} />}
            {big && !collect && <AddInput step={step} />}
            {spec?.error && <p className="sqlFail">{spec.error}</p>}
            {!!spec?.settings?.length && <Settings step={step} settings={spec.settings} columns={[...new Set(tables.flatMap((x) => (x.columns ?? []).map((c) => c.name)))]} />}
            {collect && (
              <>
                <label className="colLimit">{t("colLimit")}
                  <input inputMode="numeric" data-f="colStep:limit" value={String(n.timeLimit ?? "")} placeholder="600" onInput={(e) => {
                    e.stopPropagation();
                    const typed = e.currentTarget.value.replace(/\D/g, "");
                    edit(() => void (n.timeLimit = typed ? Number(typed) : undefined), `${id}:limit`);
                  }} onChange={() => {}} />
                </label>
                {!above && position}
              </>
            )}
          </div>
          <div className="sqlMain">
            <div className="sqlWrite">
              {write}
              {writes && more && (
                <div className="pyFix pyMore">
                  <p>{t("pyMoreTables", { name: state.N[more.step].n })}</p>
                  <code>{more.fix.shown}</code>
                  <button type="button" className="bt p" data-f="pyStep:parameter" onClick={() => area.current && insertText(area.current, more.fix.text, more.fix.start, more.fix.end)}>{t("pyFixPut")}</button>
                </div>
              )}
              {buffer?.problem && (
                <div className="pyProblem">
                  <p className="sqlFail">{buffer.problem}</p>
                  <button type="button" className="bt" data-f="pyStep:reload" onClick={() => (buffer.loaded ? reload(buffer) : void read(buffer))}>
                    {buffer.loaded ? t("pyReload") : t("pyReadAgain")}
                  </button>
                </div>
              )}
              <div className="sqlPop pyPop" hidden={!list}>
                <div id="pyStepOptions" role="listbox" aria-label={t("sqlStepCompletions")}>
                  {list?.items.map((item, i) => (
                    <div key={i} id={"pyOption" + i} role="option" title={item.signature ?? item.name} aria-selected={i === list.active}
                      onPointerDown={(e) => e.preventDefault()} onClick={() => take(i)}>
                      <span>{item.name + (item.kind !== "column" && helpFor(item.owner, item.name) ? "( )" : "")}</span>
                      <small>{item.kind === "column" ? typeName(item.type ?? "") + " · " + (tables.find((x) => x.name === item.table)?.title ?? item.table) : helpFor(item.owner, item.name)?.text() ?? item.kind}</small>
                    </div>
                  ))}
                </div>
                {big && active?.kind === "column" && <p className="popNote">{t("codeColumnsNote")}</p>}
                {activeHelp ? (
                  <div className="pyHelp fnHelp">
                    <FunctionHelp help={activeHelp} />
                  </div>
                ) : (active?.signature || active?.help) && (
                  <div className="pyHelp">
                    {active.signature && <code>{active.signature}</code>}
                    {active.help && <p>{active.help}</p>}
                  </div>
                )}
              </div>
            </div>
            <div className="sqlResult" role="status">
              <Consent state={allowed} refused={writes && tried?.data?.not_allowed ? allowing : undefined} />
              {collect && <CollectResult tried={tried} current={current} />}
              {writes && collect && tried?.data?.not_allowed && allowing && !offersAllow(allowed) && (
                <AllowButtons name="pyStep:allowFailed" count={toAllow} {...allowing} />
              )}
              {collect && tried?.data?.error && (
                <Failure key={tried.id} data={tried.data} source={buffer?.text ?? ""} tables={[]} current={current} old={!current} sample={null}
                  command={allowed?.packages?.find((p) => p.name === tried.data!.missing)?.command}
                  goTo={(line) => area.current && showLine(area.current, line)}
                  put={(fix) => area.current && insertText(area.current, fix.text, fix.start, fix.end)} />
              )}
              {!collect && <Result
                big={big}
                run={fromRun && (
                  <>
                    <Failure
                      key="run"
                      data={ran}
                      source={buffer?.text ?? ""}
                      tables={named}
                      current={!!buffer?.loaded && !dirty(buffer)}
                      old={!!buffer && dirty(buffer)}
                      sample={null}
                      command={allowed?.packages?.find((p) => p.name === ran.missing)?.command}
                      goTo={(line) => area.current && showLine(area.current, line)}
                      put={(fix) => area.current && insertText(area.current, fix.text, fix.start, fix.end)}
                    />
                    <RunTables />
                  </>
                )}
                connected={parents.length > 0}
                tried={tried}
                current={current}
                failure={tried?.data?.error && (
                  <Failure
                    key={tried.id}
                    data={tried.data}
                    source={buffer?.text ?? ""}
                    tables={named}
                    current={current}
                    old={!current}
                    sample={tried.data.partial ? 1000 : null}
                    command={allowed?.packages?.find((p) => p.name === tried.data!.missing)?.command}
                    goTo={(line) => area.current && showLine(area.current, line)}
                    put={(fix) => area.current && insertText(area.current, fix.text, fix.start, fix.end)}
                  />
                )}
                allow={!writes || offersAllow(allowed) || !allowing ? null : { count: toAllow, ...allowing }}
              />}
            </div>
            <div className="codeFoot pyFoot">
              <span className="mu">{writes ? t("pyPressOnly") : ""}</span>
              <span className="sp" />
              {buffer?.loaded && (
                <span className={dirty(buffer) ? "pyUnsaved" : "mu"} title={code}>
                  {dirty(buffer) ? t("pyUnsaved") : t("pySaved")}
                </span>
              )}
              {writes && buffer?.loaded && (
                <button type="button" className="bt" data-f="pyStep:save" disabled={!dirty(buffer) || buffer.saving} onClick={() => void save(buffer)}>
                  {t("pySave")}
                </button>
              )}
              {big && code && <code className="pyPath" title={code}>{code}</code>}
              {big && usedBy}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}

/** The path is taken when it is left or entered, not at every letter. */
export function FilePath({ value, onChange, label }: { value: string; onChange: (value: string) => void; label?: string }) {
  const [text, setText] = useState(value);
  const commit = () => text.trim() !== value && onChange(text.trim());
  const other = value && [...buffers.values()].find((b) => b.code !== value && b.touched && dirty(b));
  return (
    <>
      <label className="pyFile">
        {label ?? t("pyFile")}
        <input
          data-c="0"
          value={text}
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          placeholder="code/step.py"
          onInput={(e) => {
            e.stopPropagation();
            setText(e.currentTarget.value);
          }}
          onChange={() => {}}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !composing(e.nativeEvent)) commit();
          }}
        />
      </label>
      {other && <p className="pyUnsaved">{t("pyOtherUnsaved", { name: other.code })}</p>}
    </>
  );
}

function Tables({ big, kept, on, step, tables, loading, deferred, error, put }: {
  big: boolean;
  kept: (input: string) => () => string | null;
  /** The completion at which the list stands. */
  on?: Item;
  step: string;
  tables: Table[];
  loading?: boolean;
  deferred?: boolean;
  error?: string;
  put: (name: string) => void;
}) {
  const [search, setSearch] = useState("");
  const wanted = search.trim().toLowerCase();
  const search_ = tables.some((table) => table.columns?.length) && <ColumnSearch name="pyStep:search" value={search} onInput={setSearch} />;
  return (
    <>
      {big ? (
        search_
      ) : (
        <p>
          <b>{t("pyGiven")}</b> <span className="mu">{t("sqlStepClick")}</span>
        </p>
      )}
      {!tables.length && <StepNote>{t("sqlStepConnect")}</StepNote>}
      {loading && <StepNote>{t("fieldReading")}</StepNote>}
      {deferred && (
        <>
          <StepNote>{t("sqlStepColumnsLater")}</StepNote>
          <StepButton className="bt" id="pyStep:read" onClick={() => {
            inputs(step, true);
            redraw();
          }}>
            {t("sqlStepReadColumns")}
          </StepButton>
        </>
      )}
      {error && <p className="sqlFail">{error}</p>}
      {!big && search_}
      {tables.map((table) => (
        <div key={table.step} className="sqlInput">
          {big ? (
            <div className="codeInput">
              <StepIcon step={table.step} />
              <b>{table.title}</b>
              <small className="mu codeAs"><CodeName name={table.name} /></small>
              <DropInput step={step} input={table.step} kept={kept(table.step)} />
            </div>
          ) : (
            <>
              <b>{table.title}</b>
              <small className="mu">{t("pyNamed", { name: table.name })}</small>
            </>
          )}
          <div className="sqlList">
            {table.columns?.map((c, i) => c.name.toLowerCase().includes(wanted) && (
              <button key={i} type="button" data-f={`pyStep:column:${table.step}:${i}`} title={c.name + " · " + exactType(c.type)} className={on?.kind === "column" && on.name === c.name && on.table === table.name ? "on" : undefined} onClick={() => put(c.name)}>
                <span>{c.name}</span>
                <small>{typeName(c.type)}</small>
              </button>
            ))}
          </div>
        </div>
      ))}
      {big && tables.length > 0 && <p className="mu codeClickIn">{t("codeClickIn")}</p>}
    </>
  );
}

/** The fields which the parameters of the function with a default make. */
export function Settings({ step, settings, columns }: { step: string; settings: Setting[]; columns: string[] }) {
  const n = state.N[step], id = stepId(n);
  // A number half typed stays in its box and is not written.
  const [typed, setTyped] = useState<Record<string, string>>({});
  const set = (name: string, value: unknown) =>
    edit(() => {
      const next = { ...n.settings };
      if (value === undefined) delete next[name];
      else next[name] = value;
      n.settings = Object.keys(next).length ? next : undefined;
    }, `${id}:set:${name}`);
  return (
    <div className="pySettings">
      <b>{t("pyValues")}</b>
      {settings.map((setting) => {
        const given = n.settings?.[setting.name];
        const value = given !== undefined ? given : setting.default;
        const wrong = typed[setting.name] !== undefined;
        const choices = setting.kind === "column" ? columns : setting.choices;
        return (
          <label key={setting.name}>
            {setting.name}
            {choices ? (
              <select
                value={shown(value)}
                onChange={(e) => {
                  const chosen = e.currentTarget.value;
                  set(setting.name, choices.find((c) => shown(c) === chosen));
                }}
              >
                {!choices.some((c) => shown(c) === shown(value)) && <option value={shown(value)}>{shown(value)}</option>}
                {choices.map((c) => (
                  <option key={shown(c)} value={shown(c)}>{shown(c)}</option>
                ))}
              </select>
            ) : (
              <input
                type={setting.kind === "date" ? "date" : "text"}
                inputMode={setting.kind === "number" ? "decimal" : undefined}
                value={typed[setting.name] ?? shown(value)}
                aria-invalid={wrong}
                onInput={(e) => {
                  const text = e.currentTarget.value;
                  const next = setting.kind === "number" ? numberFrom(text, !!setting.whole) : setting.kind === "date" ? text || undefined : text;
                  setTyped(({ [setting.name]: _, ...rest }) => (setting.kind === "number" && text && next === undefined ? { ...rest, [setting.name]: text } : rest));
                  if (setting.kind !== "number" || !text || next !== undefined) set(setting.name, setting.kind === "number" && !text ? undefined : next);
                }}
              />
            )}
            {wrong && <small className="sqlFail">{t("pyNumber")}</small>}
          </label>
        );
      })}
    </div>
  );
}
