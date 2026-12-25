import { t } from "../../core/i18n";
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
    rows_out?: number; account?: { seconds?: number };
  };
};
export type View = {
  step: string;
  sql: string;
  connected: boolean;
  big: boolean;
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

export function SqlBox({ view, actions, write }: { view: View; actions: Actions; write: React.ReactNode }) {
  return (
    <>
      <div className="sqlHead">
        <button
          type="button"
          className="bt"
          data-f="sqlStep:run"
          title={t("sqlStepNothing")}
          disabled={!!view.result?.running && view.current}
          onClick={actions.run}
        >
          {t("sqlStepRun")}
        </button>
        <span className="sqlHint sqlNothing">{t("sqlStepNothing")}</span>
        <span className="sqlHint">{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ + Enter" : "Ctrl + Enter"}</span>
        <button type="button" className="bt" data-f="sqlStep:size" aria-expanded={view.big} onClick={() => actions.size(!view.big)}>
          {view.big ? t("sqlStepSmaller") : t("sqlStepBigger")}
        </button>
      </div>
      <div className="sqlBody">
        <div className="sqlColumns">
          <Columns view={view} actions={actions} />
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
                  <span>{item.label}</span>
                  <small>{item.note}</small>
                </div>
              ))}
            </div>
          </div>
          <Run view={view} actions={actions} />
        </div>
      </div>
    </>
  );
}

function Columns({ view, actions }: { view: View; actions: Actions }) {
  const { answer } = view;
  return (
    <>
      <p>
        <b>{t("sqlStepColumnsTitle")}</b> <span className="mu">{t("sqlStepClick")}</span>
      </p>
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
    </>
  );
}

function Input({ source, view, actions }: { source: Source; view: View; actions: Actions }) {
  const columns = source.columns || [];
  const chip = (column: Column, i: number, children: React.ReactNode) => (
    <button
      key={i}
      type="button"
      className=""
      data-f={`sqlStep:column:${source.step}:${i}`}
      title={column.name + " · " + typeName(column.type) + (column.example != null ? " · " + column.example : "")}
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
      {source.step}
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
  const search = view.search[source.step] || "";
  const wanted = search.toLowerCase();
  const found = columns.map((c, i) => [c, i] as const).filter(([c]) => c.name.toLowerCase().includes(wanted));
  return (
    <div className="sqlInput">
      <div className="sqlChips">{table}</div>
      <input
        type="search"
        data-f={"sqlStep:search:" + source.step}
        aria-label={t("fieldFindColumn") + " " + source.step}
        placeholder={t("fieldFindColumn")}
        value={search}
        // Its input is not a change of the job.
        onInput={(e) => {
          e.stopPropagation();
          actions.search(source.step, e.currentTarget.value);
        }}
        onChange={() => {}}
      />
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

function Run({ view, actions }: { view: View; actions: Actions }) {
  const { result, current } = view;
  const data = result?.data;
  const summary = (text: string) => <p className="sqlSummary">{text}</p>;
  let done = "", body: React.ReactNode;
  if (!view.connected) body = summary(t("sqlStepConnect"));
  else if (!result) body = summary(t("sqlStepNotRun"));
  else if (result.running) body = summary(t("fieldReading"));
  else if (data!.error && unfinishedBefore(view.step)) body = <StepFailure step={view.step} message={data!.error} />;
  // The old page keeps the empty summary line above a failure, and its gap.
  else if (data!.error) body = current ? <><p className="sqlSummary" /><Failure view={view} actions={actions} /></> : summary(t("sqlStepChangedError"));
  else {
    const columns = data!.columns || [], sample = data!.sample || [];
    let text = t("sqlStepOld");
    done = " sqlOld";
    if (current) {
      done = " sqlDone";
      const elapsed = data!.account?.seconds ?? result.seconds!;
      text =
        t(data!.partial ? "sqlStepRowsSoFar" : "sqlStepRows", { rows: num(data!.rows_out ?? 0) }) +
        " · " +
        (elapsed < 0.01 ? t("sqlStepUnder") : t("sqlStepSeconds", { seconds: elapsed < 0.1 ? elapsed.toFixed(2) : elapsed.toFixed(1) }));
    }
    body = (
      <>
        {summary(text)}
        <div className="sqlTable" tabIndex={0} data-f="sqlStep:table" aria-label={t("sqlStepFirstRows")}>
          <table>
            <thead>
              <tr>
                {columns.map((c, i) => (
                  <th key={i} title={c.name}>
                    {c.name}
                    <small>{typeName(c.type)}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sample.map((row, r) => (
                <tr key={r}>
                  {columns.map((c, i) => {
                    const value = show(Array.isArray(row) ? row[i] : (row as Record<string, unknown>)[c.name]);
                    return (
                      <td key={i} title={value}>
                        {value}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </>
    );
  }
  return (
    <div className={"sqlResult" + done} role="status">
      {body}
    </div>
  );
}

function Failure({ view, actions }: { view: View; actions: Actions }) {
  const data = view.result!.data!;
  const names = view.sources.flatMap((s) => (s.columns || []).map((c) => c.name));
  const missing = typeof data.column === "string" && !names.includes(data.column) ? data.column : null;
  const at = missing ? find(view.sql, missing, data.line) : undefined;
  const line = data.line ?? at?.line;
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
