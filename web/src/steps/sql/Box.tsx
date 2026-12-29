import { t } from "../../core/i18n";
import { CodeName, ColumnSearch, exactType, isNumber, ResultHead, RunFace, seconds, StepIcon } from "../../code/parts";
import { figure } from "../../core/figure";
import { state } from "../../core/store";
import { AddInput, DropInput } from "../../code/AddInput";
import { sqlUses } from "../../code/uses";
import { Tallies } from "../../code/Tallies";
import type { Tally } from "../../code/tally";
import { FunctionHelp } from "../../code/FunctionHelp";
import { helpFor } from "../../code/help";
import { codeFiles } from "../../core/code-files";
import { unfinishedBefore } from "../../core/steps";
import { num, typeName } from "../../core/values";
import { StepButton, StepFailure, StepNote } from "../../ui/StepParts";
import { find, ident, near, type Column, type Item, type Names, type Source } from "./logic";

export type Answer = {
  at?: number; loading?: boolean; data?: { inputs?: { step: string; columns?: Column[] }[]; deferred?: boolean; error?: string } };
export type Result = {
  signature: string | null;
  running: string | null;
  seconds?: number;
  data?: {
    error?: string; column?: unknown; line?: number; columns?: Column[]; sample?: unknown[]; partial?: boolean;
    rows_out?: number; rows_in?: number[]; tallies?: Record<string, Tally>; account?: { seconds?: number };
  };
};
export type View = {
  step: string;
  name: string;
  sql: string;
  connected: boolean;
  big: boolean;
  /** All rows of the inputs, or their first ones. */
  whole: boolean;
  search: Record<string, string>;
  expanded: Record<string, boolean>;
  answer: Answer;
  sources: Source[];
  result?: Result;
  current: boolean;
  items: Item[] | null;
  active: number;
  names: Names;
};
export type Actions = {
  whole: (all: boolean) => void;
  run: () => void;
  size: (big: boolean) => void;
  put: (text: string) => void;
  read: () => void;
  search: (step: string, text: string) => void;
  expand: (step: string, open: boolean) => void;
  accept: (at: number) => void;
  fix: (text: string, start: number, end: number) => void;
  line: (line: number) => void;
};

/** " · step", where one input alone has a column of this name. */
function from(view: View, column: string) {
  const has = view.sources.filter((s) => s.columns?.some((c) => c.name === column));
  return has.length === 1 ? " · " + has[0].title : "";
}

export function SqlBox({ view, actions, write }: { view: View; actions: Actions; write: React.ReactNode }) {
  const chosen = view.items?.[view.active];
  const chosenHelp = chosen?.group === 2 ? helpFor("sql", chosen.label) : undefined;
  return (
    <>
      <div className="sqlHead">
        {view.big && (
          <span className="codeTitle">
            <StepIcon step={view.step} />
            <b title={view.name}>{view.name}</b>{view.name === "SQL" ? null : <span className="mu"> SQL</span>}
          </span>
        )}
        <span className="pySample" role="group" aria-label={t("pySample")}>
          {[false, true].map((all) => (
            <button key={String(all)} type="button" data-f={all ? "sqlStep:all" : "sqlStep:first"} aria-pressed={view.whole === all} onClick={() => actions.whole(all)}>
              {all ? t("pyAllRows") : t("pyFirstRows")}
            </button>
          ))}
        </span>
        <button
          type="button"
          className={view.big ? "bt p" : "bt"}
          data-f="sqlStep:run"
          title={t("sqlStepNothing")}
          disabled={!!view.result?.running && view.current}
          onClick={actions.run}
        >
          <RunFace />
        </button>
        {!view.big && (
          <button type="button" className="bt" data-f="sqlStep:size" aria-expanded={false} onClick={() => actions.size(true)}>
            {t("sqlStepBigger")}
          </button>
        )}
      </div>
      <div className="sqlBody">
        <div className="sqlColumns">
          <Columns view={view} actions={actions} />
          {view.big && <AddInput step={view.step} />}
          {view.big && <Snippets actions={actions} />}
        </div>
        <div className="sqlMain">
          <div className="sqlWrite">
            {write}
            <div className="sqlPop" id="sqlStepOptions" role="listbox" aria-label={t("sqlStepCompletions")} hidden={!view.items}>
              {view.items?.map((item, i) => (
                <div
                  key={i}
                  id={"sqlOption" + i}
                  role="option"
                  title={item.label}
                  aria-selected={i === view.active}
                  onPointerDown={(e) => e.preventDefault()}
                  onClick={() => actions.accept(i)}
                >
                  <span>{item.label + (item.group === 2 && helpFor("sql", item.label) ? "( )" : "")}</span>
                  <small>{(item.group === 2 && helpFor("sql", item.label)?.text()) || item.note + (view.big && item.group === 0 ? from(view, item.label) : "")}</small>
                </div>
              ))}
              {view.big && view.sources.some((s) => s.columns?.some((c) => c.name === chosen?.label)) && <p className="popNote">{t("codeColumnsNote")}</p>}
              {chosenHelp && (
                <aside className="fnHelp" aria-hidden="true">
                  <FunctionHelp help={chosenHelp} />
                </aside>
              )}
            </div>
          </div>
          <Run view={view} actions={actions} />
          {view.big && <p className="codeFoot mu">{t("codeNoChange")}</p>}
        </div>
      </div>
    </>
  );
}

// What is often written and easy to get wrong. A press puts it at the caret.
const snippets: [string, string][] = [
  ["codeSum", "sum()"], ["codeCount", "count(*)"], ["codeRank", "rank() OVER (ORDER BY )"],
  ["codeCase", "CASE WHEN  THEN  ELSE  END"], ["codeTrunc", "date_trunc('month', )"],
];

function Snippets({ actions }: { actions: Actions }) {
  return (
    <div className="codeOften">
      <b>{t("codeOften")}</b>
      <div className="sqlChips">
        {snippets.map(([name, text]) => (
          <button key={name} type="button" title={text} data-f={"sqlStep:often:" + name} onClick={() => actions.put(text)}>
            {t(name as never)}
          </button>
        ))}
      </div>
    </div>
  );
}

function Columns({ view, actions }: { view: View; actions: Actions }) {
  const { answer } = view;
  return (
    <>
      {view.big ? (
        <ColumnSearch name="sqlStep:search" value={view.search[""] || ""} onInput={(text) => actions.search("", text)} />
      ) : (
        <p>
          <b>{t("sqlStepColumnsTitle")}</b> <span className="mu">{t("sqlStepClick")}</span>
        </p>
      )}
      {answer.loading && <StepNote>{t("fieldReading")}</StepNote>}
      {answer.data?.deferred && (
        <>
          <StepNote>{t("sqlStepColumnsLater")}</StepNote>
          <StepButton className="bt" id="sqlStep:read" onClick={actions.read}>
            {t("sqlStepReadColumns")}
          </StepButton>
        </>
      )}
      {answer.data?.error && (
        <StepFailure step={view.step} message={answer.data.error} note={(text) => <p className="sfNote sqlFail">{text}</p>} />
      )}
      {view.sources.map((source) => (
        <Input key={source.step} source={source} view={view} actions={actions} />
      ))}
      {view.big && view.sources.length > 0 && <p className="mu codeClickIn">{t("codeClickIn")}</p>}
    </>
  );
}

function Input({ source, view, actions }: { source: Source; view: View; actions: Actions }) {
  const columns = source.columns || [];
  const chip = (column: Column, i: number, children: React.ReactNode) => (
    <button
      key={i}
      type="button"
      className={view.items?.[view.active]?.label === column.name ? "on" : ""}
      data-f={`sqlStep:column:${source.step}:${i}`}
      title={column.name + " · " + exactType(column.type) + (column.example != null ? " · " + column.example : "")}
      onClick={() => actions.put(ident(view.names, column.name))}
    >
      {children}
    </button>
  );
  const table = (
    <button
      key="table"
      type="button"
      className="sqlName"
      data-f={"sqlStep:input:" + source.step}
      title={t("sqlStepTable", { name: source.title })}
      onClick={() => actions.put(ident(view.names, source.step))}
    >
      {view.big && <StepIcon step={source.step} />}
      <span>{view.big ? source.title : source.step}</span>
    </button>
  );
  const expanded = view.big || view.expanded[source.step];
  if (!expanded)
    return (
      <div className="sqlInput">
        <div className="sqlChips">
          {table}
          {columns.slice(0, 8).map((c, i) => chip(c, i, c.name))}
          {columns.length > 8 && (
            <button type="button" className="sqlMore" data-f={"sqlStep:more:" + source.step} onClick={() => actions.expand(source.step, true)}>
              {t("sqlStepMore", { n: num(columns.length - 8) })}
            </button>
          )}
        </div>
      </div>
    );
  const search = view.search[view.big ? "" : source.step] || "";
  const wanted = search.toLowerCase();
  const found = columns.map((c, i) => [c, i] as const).filter(([c]) => c.name.toLowerCase().includes(wanted));
  return (
    <div className="sqlInput">
      <div className="sqlChips">
        {table}
        {view.big && <DropInput step={view.step} input={source.step} kept={() => (sqlUses(view.sql, source.step) ? t("codeKeepInQuery", { name: source.step }) : "")} />}
      </div>
      {view.big ? (
        source.title !== source.step && <small className="mu codeNamed"><CodeName name={source.step} /></small>
      ) : (
        <ColumnSearch name={"sqlStep:search:" + source.step} label={t("fieldFindColumn") + " " + source.step} value={search} onInput={(text) => actions.search(source.step, text)} />
      )}
      <div className="sqlList">
        {found.map(([c, i]) =>
          chip(c, i, (
            <>
              <span>{c.name}</span>
              <small>{typeName(c.type)}</small>
            </>
          )),
        )}
        {!found.length && <StepNote>{t(columns.length ? "fieldNoMatch" : "fieldColumnsUnknown")}</StepNote>}
      </div>
      {!view.big && (
        <button type="button" className="sfLink" data-f={"sqlStep:less:" + source.step} onClick={() => actions.expand(source.step, false)}>
          {t("sqlStepLess")}
        </button>
      )}
    </div>
  );
}

const show = (v: unknown) => (v === null || v === undefined ? "NULL" : typeof v === "object" ? JSON.stringify(v) : String(v));

/** Whether a Python step is among what feeds this one. */
const takesPython = (step: string): boolean => state.E.some(([from, to]) => to === step && (state.N[from].t === "py" || takesPython(from)));

function Run({ view, actions }: { view: View; actions: Actions }) {
  const { result, current, big } = view;
  const data = result?.data;
  const summary = (text: string) => <p className="sqlSummary">{text}</p>;
  let done = "", body: React.ReactNode, head: React.ReactNode = big && <ResultHead title={t("codeResult")} />;
  if (!view.connected) body = summary(t("sqlStepConnect"));
  else if (!result) body = summary(t("sqlStepNotRun"));
  else if (result.running) body = summary(t("fieldReading"));
  else if (data!.error && unfinishedBefore(view.step)) body = <StepFailure step={view.step} message={data!.error} />;
  else if (data!.error) {
    const line = current ? fault(view).line : undefined;
    if (big && line) head = <ResultHead title={t("codeStopped")} chips={<span className="chip bad">{t("codeLine", { line })}</span>} />;
    // The old page keeps the empty summary line above a failure, and its gap.
    body = current ? <><p className="sqlSummary" /><Failure view={view} actions={actions} /></> : summary(t("sqlStepChangedError"));
  } else {
    const columns = data!.columns || [], sample = data!.sample || [];
    const before = new Set(view.sources.flatMap((s) => (s.columns || []).map((c) => c.name)));
    // A column is new only where the columns of every input are known.
    const added = view.sources.every((s) => s.columns) ? columns.filter((c) => !before.has(c.name)) : [];
    const texts = added.filter((c) => typeName(c.type) === t("typeText")).map((c) => c.name);
    const rows = sample.map((row) => Object.fromEntries(columns.map((c, i) => [c.name, Array.isArray(row) ? row[i] : (row as Record<string, unknown>)[c.name]])));
    const count = t("sqlStepRows", { rows: num(data!.rows_out ?? 0) }) + (data!.rows_in?.length === 1 && data!.rows_in[0] === data!.rows_out ? " " + t("resultUnchanged") : "");
    const elapsed = seconds(data!.account?.seconds ?? result.seconds!);
    done = current ? " sqlDone" : " sqlOld";
    if (big)
      head = (
        <ResultHead
          title={t("codeResult")}
          chips={
            <>
              <span className="chip">{count}</span>
              {!current && <span className="chip old" title={t("sqlStepOld")}>{t("codeOld")}</span>}
              {current && added.length > 0 && <span className="chip">{"+ " + added.map((c) => c.name).join(", ")}</span>}
            </>
          }
          end={<span className="mu">{elapsed}</span>}
        />
      );
    body = (
      <>
        {!big && summary(current ? count + " · " + elapsed : t("sqlStepOld"))}
        {current && (data!.partial || !big) && <p className={data!.partial ? "sqlFirstNote" : "mu"}>{t(data!.partial ? "sqlFirstNote" : "sqlAllNote")}</p>}
        <div className="sqlTable" tabIndex={0} data-f="sqlStep:table" aria-label={t("sqlStepFirstRows")}>
          <table>
            <thead>
              <tr>
                {columns.map((c, i) => (
                  <th key={i} title={c.name + " · " + exactType(c.type)} className={(added.includes(c) ? "resultNew " : "") + (isNumber(c.type) ? "num" : "")}>
                    {c.name}
                    {added.includes(c) && !big && <em>{t("resultNew")}</em>}
                    {!big && <small>{typeName(c.type)}</small>}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sample.map((row, r) => (
                <tr key={r}>
                  {columns.map((c, i) => {
                    const given = Array.isArray(row) ? row[i] : (row as Record<string, unknown>)[c.name];
                    const empty = big && (given === null || given === undefined);
                    const value = empty ? t("pyEmptyCell") : show(given);
                    return (
                      <td key={i} title={value} className={(isNumber(c.type) ? "num " : "") + (empty ? "emptyCell" : "")}>
                        {isNumber(c.type) && !empty ? figure(c.name, value) : value}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {current && <Tallies columns={texts} rows={rows} given={data!.tallies} total={data!.rows_out ?? 0} />}
      </>
    );
  }
  return (
    <div className={"sqlResult" + done} role="status">
      {head}
      {result && codeFiles.dirty() && takesPython(view.step) && <p className="pyOld">{t("pyUsesSaved")}</p>}
      {body}
    </div>
  );
}

/** The line an error names, or where its unknown column is written. */
function fault(view: View) {
  const data = view.result!.data!;
  const names = view.sources.flatMap((s) => (s.columns || []).map((c) => c.name));
  const missing = typeof data.column === "string" && !names.includes(data.column) ? data.column : null;
  const at = missing ? find(view.sql, missing, data.line) : undefined;
  return { data, names, missing, at, line: data.line ?? at?.line };
}
export const errorLine = (view: View) => (view.current && !view.result!.running && view.result!.data?.error ? fault(view).line : undefined);

function Failure({ view, actions }: { view: View; actions: Actions }) {
  const { data, names, missing, at, line } = fault(view);
  const message = missing ? t("sqlStepUnknown", { name: missing }) : data.error!;
  const where = line ? t("sqlStepOnLine", { line }) : "";
  // A syntax error already names its line.
  const prefix = where && !message.toLowerCase().includes(where.toLowerCase()) ? where + " · " : "";
  const close = missing && near(missing, names);
  return (
    <>
      <p className="sqlFail">{"✕ " + prefix + message}</p>
      {close && at && (
        <StepButton className="bt sqlFix" id="sqlStep:fix" onClick={() => actions.fix(ident(view.names, close), at.start, at.end)}>
          {t("sqlStepUse", { name: close })}
        </StepButton>
      )}
      {!!line && (
        <StepButton className="sfLink sqlFix" id="sqlStep:line" onClick={() => actions.line(line)}>
          {t("sqlStepGoLine", { line })}
        </StepButton>
      )}
    </>
  );
}
