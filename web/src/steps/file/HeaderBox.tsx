// The header of a CSV file, right below its path.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import { editorRead, onStale } from "../../core/server";
import { edit, redraw, serialize, state } from "../../core/store";
import type { Step } from "../../core/types";
import { num } from "../../core/values";
import {
  box, chosenLine, headerChange, headerFault, headerFor, headerOf, lineAbove, namesOf, typesFor, writeHeader, type Line, type Top,
} from "./header";

type Answer = Partial<Top> & { remote?: boolean; error?: string };
const CHIPS = 30;

/** `fresh` says that the path was changed since the panel opened, so nobody has seen this file's lines. */
export function HeaderBox({ step, n, fresh }: { step: string; n: Step; fresh: boolean }) {
  const header = headerOf(n), names = namesOf(header), said = JSON.stringify(header);
  const failed = state.S[step] === "failed" ? n.error || n.previousError || n.record?.error || " " : "";
  const [answer, setAnswer] = useState<Answer>({});
  const [toggled, setToggled] = useState<boolean | null>(null);
  // These hold until the setting changes again, as by Undo.
  const [clicked, setClicked] = useState<{ line: number; said: string } | null>(null);
  const [took, setTook] = useState<{ gone: string[]; added: string[]; said: string } | null>(null);
  const [asked, setAsked] = useState(false);
  const [stale, setStale] = useState(0);
  useEffect(() => onStale(() => setStale((x) => x + 1)), []);
  // The names before any line was chosen here, and the types put aside since.
  const began = useRef(names), aside = useRef<Record<string, string>>(Object.create(null));
  const shownAnswer = useRef<(() => void) | null>(null);

  useLayoutEffect(() => {
    let gone = false;
    const reading = new Promise<void>((done) => (shownAnswer.current = done));
    box.reading = fresh ? reading : null;
    const timer = setTimeout(async () => {
      const found: Answer = await editorRead("header", { job: state.job, steps: serialize(), key: step, stopped: failed, remote: asked })
        .catch((e) => ({ error: e.message }));
      if (!gone) setAnswer(found);
    }, 100);
    return () => {
      gone = true;
      clearTimeout(timer);
      endReading();
    };
  }, [said, n.c[2][1], n.c[3][1], failed, asked, stale]);

  useEffect(() => {
    if (Object.keys(answer).length) endReading();
  }, [answer]);

  const top = answer.lines ? (answer as Top) : null;
  const held = clicked?.said === said ? clicked.line : null;
  const at = top && chosenLine(top, header, held);
  const line = top?.lines.find((x) => x.line === at);
  // The names are gone from this file. An answer to the setting before says nothing of it.
  const missing = (top && names && held === null && top.found === null && top.missing) || [];
  const stopped = missing.length > 0 && !!failed && !!top?.stopped;
  const fault = !top ? "" : missing.length ? "" : headerFault(top, header, line);
  const proposed = top && line && !fault && !names && header !== "false" && line.line !== top.first ? line.fields : null;
  const open = toggled ?? !!(proposed || missing.length || fault);
  const change = took?.said === said ? took : null;

  // The frame asks for these when the step is finished.
  const blocks = fault || (stopped ? missingWords(missing, names!, true) : "");
  useLayoutEffect(() => {
    const before = box.step === n ? JSON.stringify([box.fault, box.proposed]) : JSON.stringify(["", null]);
    Object.assign(box, { step: n, fault: blocks, proposed });
    if (before !== JSON.stringify([blocks, proposed])) redraw();
  });
  useLayoutEffect(() => () => void (box.step === n && Object.assign(box, { step: null, fault: "", proposed: null })), [n]);

  const pick = (x: Line) => {
    if (!x.usable || lineAbove(top!, x)) {
      if (header === "false") writeHeader(n, "");
      setClicked({ line: x.line, said: JSON.stringify(headerOf(n)) });
      return;
    }
    const next = headerFor(top!, x, header), turned = began.current && headerChange(began.current, x.fields);
    const now = JSON.stringify(next);
    setClicked({ line: x.line, said: now });
    setTook(turned && { ...turned, said: now });
    setToggled(true);
    if (now === said) return;
    edit(() => {
      (n.c[4] as any)[1] = next;
      // A type for a column which the file no longer has would stop the next run.
      if (names) {
        const kept = typesFor(n.types || {}, aside.current, names, x.fields);
        n.types = Object.keys(kept).length ? kept : undefined;
      }
    });
  };

  const none = header === "false";
  const first = top?.lines.find((x) => x.line === top.first);
  const shown = none ? Array.from({ length: top?.width ?? 0 }, (_, i) => "f" + i) : line?.fields ?? names ?? [];
  const guess = top?.lines.find((x) => x.line === top.guess);
  return (
    <div className="w" id="csvHeader">
      {missing.length ? (
        <div className="hdNote bad" role="status" data-stopped={stopped || undefined}>
          <b>{missingWords(missing, names!, stopped)}</b><br />
          {fill(t("headerBefore"), { names: names!.join(", ") })}{stopped && !state.outcome?.tables_loaded ? " " + t("headerTableKept") : ""}
          {guess?.usable ? <><br /><button type="button" className="bt" data-f="headerTake" onClick={() => pick(guess)}>{t("headerTake")}</button></> : null}
        </div>
      ) : null}
      <div className="hdTop">
        <b>{n.c[4][0]}</b>
        <span>{none ? t("headerNoLine") : missing.length ? "" : at ? fill(t("headerLine"), { n: num(at) }) : names ? "" : fill(t("headerLine"), { n: 1 })}</span>
        <button type="button" className="tx" data-c="4" aria-expanded={open} aria-describedby="hint4" onClick={() => {
          setToggled(!open);
          if (!open) setAsked(true);
        }}>{t(open ? "headerFold" : "headerChange")}</button>
      </div>
      {/* The reason stands below in the box, this one only for the frame. */}
      <small className="fieldError" id="hint4" style={{ display: "none" }} />
      {answer.remote && !open ? <small className="mu">{t("headerRemote")}</small> : null}
      {/* A file which is not there, or is empty, is said without opening the box. */}
      {answer.error && !(open && top) ? <p className="hdFile" role="status">{answer.error}</p> : null}
      {open ? (
        <>
          {top ? (
            <>
              <p className="hdFile">{fill(t("headerPick"), { file: top.file })}</p>
              <div className="hdLines">
                {top.lines.map((x) => {
                  const head = x.line === at, above = !head && x.line < (none ? top.first : at ?? 0);
                  return (
                    <button type="button" key={x.line} data-line={x.line} title={x.text} aria-pressed={head}
                      className={head ? "head" : above ? "above" : undefined} onClick={() => pick(x)}>
                      <i>{num(x.line)}</i><span>{x.text}</span><em>{head ? n.c[4][0] : above ? t("headerSkipped") : ""}</em>
                    </button>
                  );
                })}
              </div>
            </>
          ) : null}
          <label className="hdNone">
            <input type="checkbox" id="headerless" checked={none} onChange={(e) => {
              const now = e.currentTarget.checked;
              setTook(null);
              setToggled(true);
              if (now) writeHeader(n, "false");
              else writeHeader(n, first && guess?.usable && guess !== first ? guess.fields : "");
            }} />
            {t("headerless")}
          </label>
        </>
      ) : null}
      {fault ? <div className="hdNote bad" role="status">{fault}</div> : !missing.length && shown.length ? (
        <div className="hdNames">
          <small>{shown.length === 1 ? t("tbColumnCountOne") : fill(t("tbColumnCount"), { count: num(shown.length) })}</small>
          {shown.slice(0, CHIPS).map((name, i) => <span key={i}>{name}</span>)}
          {shown.length > CHIPS ? <small>{fill(t("andMore"), { n: num(shown.length - CHIPS) })}</small> : null}
        </div>
      ) : null}
      {proposed ? <small className="mu">{t("headerWhenDone")}</small> : null}
      {change ? <div className="hdNote" role="status">{tookWords(change, !!n.raw && n.c[1][1] === "true")}</div> : null}
    </div>
  );

  function endReading() {
    shownAnswer.current?.();
    shownAnswer.current = null;
    box.reading = null;
  }
}

function missingWords(missing: string[], names: string[], stopped: boolean) {
  if (missing.length === names.length) return t(stopped ? "headerStoppedNone" : "headerLacksNone");
  return fill(t(stopped ? "headerStopped" : "headerLacks"), { columns: missing.join(", ") });
}

function tookWords({ gone, added }: { gone: string[]; added: string[] }, raw: boolean) {
  const names = { gone: gone.join(", "), added: added.join(", ") };
  return fill(t(!added.length ? "headerTookLess" : raw ? "headerTookRaw" : "headerTook"), names);
}
