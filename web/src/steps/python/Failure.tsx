// A failed try or run: where it stopped, what that proves, the rows of an empty
// value and, for the usual mistakes, a change to press in. Nothing changes unasked.
import { useEffect, useState } from "react";
import { has } from "../../core/can";
import { askStep } from "../../code/inputs";
import { isNumber, ResultHead } from "../../code/parts";
import { figure } from "../../core/figure";
import { t } from "../../core/i18n";
import { serialize, state } from "../../core/store";
import { num, sqlName } from "../../core/values";
import { Station } from "../../canvas/Station";
import { station } from "../../canvas/cards";
import { explain, type Explained, type Fix } from "./explain";
import type { Outcome } from "./state";

export type Named = { step: string; name: string; columns: string[] };

type Rows = { rows_out: number; partial?: boolean; columns: { name: string; type?: string }[]; sample: unknown[] };

/** The rows of an input which have no value in the column, as far as they are read. */
function useEmptyRows(step: string | undefined, column: string | undefined, sample: number | null) {
  const [found, setFound] = useState<Rows>();
  useEffect(() => {
    setFound(undefined);
    if (!step || !column) return;
    let gone = false;
    const probe = { type: "sql", query: `SELECT * FROM ${sqlName(step)} WHERE ${sqlName(column)} IS NULL`, inputs: [step] };
    askStep<Rows & { error?: string }>("empty_rows_probe", "effect", { load: true, steps: { ...serialize(), empty_rows_probe: probe }, ...(sample && { sample }) })
      .then((data) => !gone && !data.error && data.rows_out > 0 && setFound(data));
    return () => void (gone = true);
  }, [step, column, sample]);
  return found;
}

function EmptyRows({ found, column }: { found: Rows; column: string }) {
  const cell = (row: unknown, i: number, name: string) => (Array.isArray(row) ? row[i] : (row as Record<string, unknown>)[name]);
  const kind = (c: Rows["columns"][number]) => (c.name === column ? "pyAt " : "") + (isNumber(c.type) ? "num" : "");
  return (
    <div className="sqlTable" tabIndex={0} data-f="pyStep:emptyRows">
      <table>
        <thead>
          <tr>{found.columns.map((c) => <th key={c.name} className={kind(c)}>{c.name}</th>)}</tr>
        </thead>
        <tbody>
          {found.sample.slice(0, 5).map((row, r) => (
            <tr key={r}>
              {found.columns.map((c, i) => {
                const value = cell(row, i, c.name);
                const empty = value === null || value === undefined;
                return <td key={c.name} className={kind(c) + (empty ? " emptyCell" : "")}>{empty ? t("pyEmptyCell") : isNumber(c.type) ? figure(c.name, String(value)) : String(value)}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The values Python's side words itself, in the words of the page. */
function said(value: string) {
  if (value === "None") return t("pyNone");
  const table = /^table with (\d+) rows, (\d+) columns$/.exec(value);
  return table ? t("pyTableValue", { rows: num(Number(table[1])), columns: num(Number(table[2])) }) : value;
}

function title(found: Explained) {
  if (found.kind === "column") return t("pyNoColumn", { name: found.column });
  if (found.kind === "empty") return found.variable ? t("pyEmptyValue", { name: found.variable }) : t("pyEmptySomething");
  if (found.kind === "package") return t("pyNoPackage", { name: found.name });
  if (found.kind === "nothing") return t("pyNoTable");
  return "";
}

/** What the run did with the tables of the job. */
export function RunTables() {
  const loads = Object.keys(state.N).filter((k) => state.N[k].t === "load");
  const kept = loads.filter((k) => ["blocked", "failed"].includes(state.S[k]) && !(state.N[k].record as { committed?: unknown } | undefined)?.committed);
  const loaded = loads.filter((k) => state.S[k] === "ok").length;
  const line = (key: string, name: string, what: string) => (
    <div key={key} className="runTable">
      <Station {...station("sv", "load", "new")} />
      <span>
        <b>{name}</b>
        <small className="mu">{what}</small>
      </span>
    </div>
  );
  return (
    <div className="runTables">
      {kept.map((k) => line(k, state.N[k].n, t("pyTableKept")))}
      {loaded > 0 && line("loaded", t("pyOtherTables", { n: num(loaded) }), t("pyTableLoaded"))}
    </div>
  );
}

export function Failure({ data, source, tables, current, old, sample, command, goTo, put }: {
  data: Outcome;
  source: string;
  tables: Named[];
  /** Whether the code and its inputs are those of the try. */
  current: boolean;
  /** Whether to say that the error is older than the code. */
  old: boolean;
  sample: number | null;
  command?: string;
  goTo: (line: number) => void;
  put: (fix: Fix) => void;
}) {
  const [copied, setCopied] = useState(false);
  const found = explain({ ...data, error: data.error! }, source, tables);
  // A line of another file of the project is not a line of this one.
  const here = data.error_file ? data.error_file === data.file : !data.file || data.error!.includes(data.file);
  const fix = current && here && "fix" in found ? found.fix : undefined;
  const empty = current && found.kind === "empty" && found.column ? tables.find((x) => x.name === found.table) : undefined;
  const column = found.kind === "empty" ? found.column : undefined;
  const rows = useEmptyRows(empty?.step, column, sample);
  const values = Object.entries(data.locals ?? {});
  // What Python printed stands apart from the traceback, which is folded away.
  const at = data.output?.indexOf("Traceback (most recent call last):") ?? -1;
  const printed = at < 0 ? data.output : data.output!.slice(0, at);
  const trace = at < 0 ? "" : data.output!.slice(at);
  const original = found.kind === "plain" ? trace : [data.error, trace].filter(Boolean).join("\n\n");
  return (
    <>
      <ResultHead
        title={t("codeStopped")}
        chips={
          <>
            {!!data.line && (
              <button type="button" className="chip bad" data-f="pyStep:line" title={t("sqlStepGoLine", { line: data.line })} onClick={() => goTo(data.line!)}>
                {t("codeLine", { line: data.line })}
              </button>
            )}
            {old && <span className="chip old" title={t("pyOldResult")}>{t("codeOld")}</span>}
          </>
        }
        end={
          <button type="button" className="sfLink" data-f="pyStep:copyError" onClick={() => void navigator.clipboard.writeText([data.error, trace].filter(Boolean).join("\n\n")).then(() => setCopied(true))}>
            {copied ? t("pyCopied") : t("pyCopyError")}
          </button>
        }
      />
      <div className="pyPlain">
        <b>{found.kind === "plain" ? data.error : title(found)}</b>
        {found.kind === "column" && (
          <span>
            {found.near ? t("pyNearColumn", { name: found.near }) + " " : ""}
            {t("pyHasColumns", { names: found.has.join(", ") })}
          </span>
        )}
        {rows && empty && <span className="pyWhich">{t(rows.partial ? "pyEmptyRowsFirst" : "pyEmptyRowsAll", { n: num(rows.rows_out), table: empty.name, column: column! })}</span>}
      </div>
      {values.length > 0 && (
        <dl className="pyLocals">
          <p>{t("pyWhenStopped")}</p>
          {values.map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd className={String(value) === "None" ? "emptyCell" : undefined}>{said(String(value))}</dd>
            </div>
          ))}
        </dl>
      )}
      {rows && empty && <EmptyRows found={rows} column={column!} />}
      {found.kind === "package" && command && (
        <div className="pyFix">
          <b>{t("pyFix")}</b>
          <p>{t("pyInstall")}</p>
          <code>{command}</code>
        </div>
      )}
      {fix && has("python.write") && (
        <div className="pyFix">
          <b>{t("pyFix")}</b>
          <p>{t(found.kind === "column" ? "pyFixColumn" : found.kind === "nothing" ? "pyFixReturn" : "pyFixEmpty")}</p>
          <code>{fix.shown}</code>
          <button type="button" className="bt p" data-f="pyStep:fix" onClick={() => put(fix)}>{t("pyFixPut")}</button>
        </div>
      )}
      {original && (
        <details className="pyOriginal">
          <summary>{t("pyOriginal")}</summary>
          <pre tabIndex={0}>{original}</pre>
        </details>
      )}
      {!!printed?.trim() && (
        <>
          <b>{t("pyPrinted")}</b>
          <pre className="pyOutput" tabIndex={0}>{printed}</pre>
        </>
      )}
    </>
  );
}
