// The switch which lets the code of a project run, and what a try gave.
import { exactType, isNumber, ResultHead, seconds } from "../../code/parts";
import { figure } from "../../core/figure";
import { Tallies } from "../../code/Tallies";
import { useState } from "react";
import { t } from "../../core/i18n";
import { num, typeName } from "../../core/values";
import { askAgain, change, python, type Consent as Allowed, type Try } from "./state";

/** Off until the person switches it on for this project on this computer. */
export function Consent({ state }: { state?: Allowed }) {
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [failed, setFailed] = useState("");
  if (!state) return <p className="mu">{t("fieldReading")}</p>;
  if (state.error)
    return (
      <>
        <p className="sqlFail">{state.error}</p>
        <button type="button" className="bt sqlFix" data-f="pyStep:again" onClick={askAgain}>{t("codeLoadAgain")}</button>
      </>
    );
  const files = state.files ?? [];
  const act = async (body: Record<string, unknown>) => setFailed((await change(body)) ?? "");
  const look = async (path: string) => {
    if (texts[path] !== undefined) return setTexts(({ [path]: _, ...rest }) => rest);
    // Names in this list start at the project, not at the folder of the job.
    const answer = await python<{ text?: string; error?: string }>({ job: { filename: "_.yaml" }, op: "read", code: path });
    setTexts((old) => ({ ...old, [path]: answer.text ?? answer.error ?? "" }));
  };
  const changed = files.filter((f) => !f.approved);
  const list = (
    <>
      {!!files.length && (
        <ul className="pyFiles">
          {(state.enabled ? changed : files).map((file) => (
            <li key={file.path}>
              <button type="button" className="sfLink" data-f={"pyStep:look:" + file.path} aria-expanded={texts[file.path] !== undefined} onClick={() => void look(file.path)}>
                {file.path}
              </button>
              <small className="mu">{t("pyLines", { n: num(file.lines) })}{file.jobs.length ? " · " + file.jobs.join(", ") : ""}</small>
              {texts[file.path] !== undefined && <pre tabIndex={0}>{texts[file.path]}</pre>}
            </li>
          ))}
        </ul>
      )}
      {state.problems?.map((problem) => <p key={problem} className="sqlFail">{problem}</p>)}
    </>
  );
  const allow = () => void act({ op: "enable", files: Object.fromEntries(files.map((f) => [f.path, f.sha256])) });
  return (
    <>
      {!state.enabled ? (
        <div className="pyOff">
          <b>{t("pyOffTitle")}</b>
          <p>{t("pyOffMeans")}</p>
          <p>{t(files.length ? "pyOffRead" : "pyOffEmpty")}</p>
          {list}
          <button type="button" className="bt p" data-f="pyStep:enable" onClick={allow}>{t("pyEnable")}</button>
        </div>
      ) : (
        <>
          {!!changed.length && (
            <div className="pyOff">
              <b>{t("pyFilesChanged")}</b>
              {list}
              <button type="button" className="bt p" data-f="pyStep:allow" onClick={allow}>{t("pyAllow")}</button>
            </div>
          )}
          <p className="pyOn">
            <span className="mu">{t("pyOn")}</span>{" "}
            <button type="button" className="sfLink" data-f="pyStep:disable" onClick={() => void act({ op: "disable" })}>{t("pyDisable")}</button>
          </p>
        </>
      )}
      {state.venv && (
        <label className="pyInterpreter">
          {t("pyInterpreter")}
          <select value={state.interpreter} onChange={(e) => void act({ op: "interpreter", interpreter: e.currentTarget.value })}>
            <option value="icebrewer">{t("pyOfIcebrewer", { version: state.version })}</option>
            <option value="venv">{t("pyOfProject")}</option>
          </select>
        </label>
      )}
      {state.packages?.filter((p) => !p.installed).map((p) => (
        <p key={p.name} className="pyMissing">
          {t("pyMissing", { name: p.name })} <code>{p.command}</code>
        </p>
      ))}
      {failed && <p className="sqlFail">{failed}</p>}
    </>
  );
}

const cell = (v: unknown) => (v === null || v === undefined ? "NULL" : typeof v === "object" ? JSON.stringify(v) : String(v));

/** Whether the box above the result has its own button to allow the files. */
export const offersAllow = (state?: Allowed) =>
  !!state && !state.error && (!state.enabled || !!state.files?.some((f) => !f.approved));

export function Result({ big, connected, tried, current, failure, run, allow }: {
  big: boolean;
  /** What is shown of a run which failed here, while nothing was tried since. */
  run?: React.ReactNode;
  connected: boolean;
  tried?: Try;
  current: boolean;
  /** How many first rows of the sources were tried, null for all. */
  /** What is shown of the error of a failed try. */
  failure?: React.ReactNode;
  /** Null where the box above offers it already. */
  allow: null | (() => void);
}) {
  const headed = (body: React.ReactNode) => (
    <>
      {big && <ResultHead title={t("codeResult")} />}
      {body}
    </>
  );
  if (!connected) return headed(<p className="sqlSummary">{t("sqlStepConnect")}</p>);
  if (run) return <>{run}</>;
  if (!tried) return headed(<p className="sqlSummary">{t("sqlStepNotRun")}</p>);
  if (tried.running) return headed(<p className="sqlSummary">{t("pyRunning")}</p>);
  const data = tried.data!;
  const output = data.output ? (
    <>
      <b>{t("pyPrinted")}</b>
      <pre className="pyOutput" tabIndex={0}>{data.output}</pre>
    </>
  ) : null;
  const old = !current && <p className="pyOld">{t("pyOldResult")}</p>;
  if (data.stopped) return headed(<p className="sqlSummary">{t("pyStopped")}</p>);
  // Nothing stopped at a line where no answer came.
  if (data.lost) return headed(<p className="sqlFail">{data.error}</p>);
  if (data.error)
    return (
      <>
        {failure}
        {data.not_allowed && allow && (
          <button type="button" className="bt sqlFix" data-f="pyStep:allowFailed" onClick={allow}>{t("pyAllow")}</button>
        )}
      </>
    );
  const columns = data.columns ?? [], rows = data.rows ?? [];
  const before = new Set((data.inputs ?? []).flatMap((x) => x.columns.map((c) => c.name)));
  const added = before.size ? columns.filter((c) => !before.has(c.name)).map((c) => c.name) : [];
  const count = data.row_count ?? rows.length;
  const unchanged = data.inputs?.length === 1 && data.inputs[0].rows === count;
  const texts = columns.filter((c) => added.includes(c.name) && /string|utf8/i.test(c.type)).map((c) => c.name);
  const counted = t("sqlStepRows", { rows: num(count) }) + (unchanged ? " " + t("resultUnchanged") : "");
  const shown = count > rows.length ? t("pyShown", { n: num(rows.length) }) : "";
  const took = seconds(tried.seconds ?? 0);
  return (
    <>
      {big ? (
        <ResultHead
          title={t("codeResult")}
          chips={
            <>
              <span className="chip">{counted}</span>
              {!current && <span className="chip old" title={t("pyOldResult")}>{t("codeOld")}</span>}
              {current && added.length > 0 && <span className="chip pyAdded">+ {added.join(", ")}</span>}
            </>
          }
          end={<span className="mu">{took}</span>}
        />
      ) : (
        <>
          {old}
          <p className="sqlSummary">{[counted, took, shown].filter(Boolean).join(" · ")}</p>
        </>
      )}
      {big && shown && <p className="mu pyShownNote">{shown}</p>}
      {data.partial && <p className="sqlFirstNote">{t("sqlFirstNote")}</p>}
      {!big && added.length > 0 && <p className="pyAdded">+ {added.join(", ")}</p>}
      {data.notes?.map((note) => <p key={note} className="pyNote">{note}</p>)}
      <div className={"sqlTable" + (current ? "" : " pyFaded")} tabIndex={0} data-f="pyStep:table" aria-label={t("sqlStepFirstRows")}>
        <table>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.name} title={c.name + " · " + exactType(c.type)} className={(added.includes(c.name) ? "resultNew " : "") + (isNumber(c.type) ? "num" : "")}>
                  {c.name}
                  {!big && added.includes(c.name) && <em>{t("resultNew")}</em>}
                  {!big && <small>{typeName(c.type)}</small>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={r}>
                {columns.map((c) => {
                  const empty = big && (row[c.name] === null || row[c.name] === undefined);
                  const value = empty ? t("pyEmptyCell") : cell(row[c.name]);
                  return <td key={c.name} title={value} className={(isNumber(c.type) ? "num " : "") + (empty ? "emptyCell" : "")}>{isNumber(c.type) && !empty ? figure(c.name, value) : value}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Tallies columns={texts} rows={rows} given={data.tallies} total={count} />
      {output}
    </>
  );
}
