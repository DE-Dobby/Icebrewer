// The settings of a file step: where the files are, how they are read, and which
// part of each document.
import { useEffect, useRef, useState, useLayoutEffect } from "react";
import { createPortal } from "react-dom";
import { t } from "../../core/i18n";
import { csvPath } from "../../core/model";
import { editorRead } from "../../core/server";
import { edit, followSource, redraw, state, stepId } from "../../core/store";
import { num } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { useEditor } from "../../editor/useEditor";
import { PathPick } from "../../dialogs/browse/PathPick";
import { HeaderBox } from "./HeaderBox";
import { RunDatePath } from "../runDate";
import { SkipSetting } from "../documents/SkipSetting";
import { partsApi, type Ask } from "../parts/api";
import { Chooser, type Open } from "../parts/Chooser";
import { hasSection, withChoice, type Choice } from "../parts/model";
import { PartsSection } from "../parts/Section";
import { run } from "../parts/stopped";

const ask: Ask = async (action, body) => {
  const answer = await editorRead(action, { job: state.job, ...body });
  if (answer.error) throw Error(answer.error);
  return answer;
};
const api = partsApi(ask);

export function FilePanel({ step: key, n }: PanelProps) {
  const s = useEditor();
  const id = stepId(n);
  const path = n.c[0][1];
  const [open, setOpen] = useState<Open | null>(null);
  const serial = useRef(0);
  const field = useRef<HTMLInputElement>(null);
  // Another path names other files, once the field is left.
  const [pattern, setPattern] = useState(path.trim());
  // The path as this box last wrote it. Another one came from elsewhere, as from Undo.
  const written = useRef(path);
  const opened = useRef(path.trim());
  useEffect(() => {
    const input = field.current!;
    const left = () => setPattern(input.value.trim());
    input.addEventListener("change", left);
    return () => input.removeEventListener("change", left);
  }, []);
  useLayoutEffect(() => {
    if (path === written.current) return;
    written.current = path;
    setPattern(path.trim());
  }, [path]);

  const [suggested, setSuggested] = useState<string[]>([]);
  const typed = useRef(false);
  useEffect(() => {
    let gone = false;
    const ask = async () => {
      const found = await editorRead("paths", { prefix: path }).catch(() => null);
      if (!gone && found?.paths) setSuggested(found.paths);
    };
    const timer = setTimeout(ask, typed.current ? 150 : 0);
    typed.current = true;
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [path]);

  const store = (file: string, choice: Choice | null) => {
    if (run.stopped?.file === file) run.stopped = null;
    edit(() => {
      const parts = withChoice(n.parts, file, choice);
      if (parts) n.parts = parts;
      else delete n.parts;
    });
  };
  // The old page puts a line for the message under every field, empty or not.
  const hint = (i: number) => <small className="fieldError" id={`hint${i}`} />;
  const text = (i: number) => (
    <input data-c={i} aria-describedby={`hint${i}`} value={n.c[i][1]} onInput={(e) => {
      const value = e.currentTarget.value;
      edit(() => void (n.c[i][1] = value), `${id}:${i}`);
    }} />
  );
  const select = (i: number, options: [string, string][]) => (
    <select data-c={i} aria-describedby={`hint${i}`} value={n.c[i][1]} onChange={(e) => {
      const value = e.target.value;
      edit(() => void (n.c[i][1] = value));
    }}>
      {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select>
  );
  const csv = { "data-csv": "", style: { display: csvPath(path) ? "" : "none" } };
  const tables = Object.values(s.N).flatMap((m) => [m.raw, (m.t === "ice" || m.t === "load") && m.c[0][1]]).filter(Boolean) as string[];
  const showParts = hasSection(pattern, n.parts);

  return (
    <>
      <div className="fs">
        <PathPick suggestions={suggested}>
          <label>
            {n.c[0][0]}
            <input ref={field} data-c="0" required list="fileChoices" aria-describedby="hint0" value={path} onInput={(e) => {
              const value = e.currentTarget.value;
              written.current = value;
              edit(() => {
                n.c[0][1] = value;
                followSource();
              }, `${id}:0`);
            }} />
          </label>
        </PathPick>
        <RunDatePath step={key} n={n} />
        {/* Not when the path is left: the click which leaves it would miss what the box moves. */}
        {csvPath(path.trim()) ? <HeaderBox key={path.trim()} step={key} n={n} fresh={path.trim() !== opened.current} /> : null}
        <details>
          <summary>{t("stepMore")}</summary>
          <label>{n.c[1][0]}{select(1, [["", t("allFiles")], ["true", t("newFiles")]])}{hint(1)}</label>
          <label {...csv}>{n.c[2][0]}{text(2)}{hint(2)}</label>
          <label {...csv}>{n.c[3][0]}{text(3)}{hint(3)}</label>
        </details>
        <SkipSetting path={path} only={n.c[1][1]} raw={!!n.raw} skip={n.unreadable === "skip"} savedPath={path}
          stopped={s.S[key] === "failed"} onChange={(value) => edit(() => void (n.unreadable = value))} />
      </div>
      {showParts ? (
        <PartsSection api={api} num={num} pattern={pattern} parts={n.parts} stopped={run.stopped}
          choose={(file) => setOpen({ serial: ++serial.current, path: file, choice: n.parts?.[file] ?? null })}
          forget={(file) => {
            store(file, null);
            redraw();
          }} />
      ) : null}
      <datalist id="knownColumns" />
      <datalist id="knownTables">{[...new Set(tables)].map((x) => <option key={x} value={x}>{x}</option>)}</datalist>
      <datalist id="fileChoices">{suggested.map((x) => <option key={x} value={x}>{x}</option>)}</datalist>
      {createPortal(<Chooser api={api} num={num} open={open} use={store} />, document.body)}
    </>
  );
}
