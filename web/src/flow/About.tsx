// What a table was compared by, and what the comparison says beside its rows.
import { t } from "../core/i18n";
import { numRows } from "../core/outcome";
import { redraw } from "../core/store";
import { num } from "../core/values";
import { calculate, flow, type FlowStep, type Options } from "./state";

function Table({ head, rows, right = [] }: { head: string[]; rows: string[][]; right?: number[] }) {
  const row = (values: string[], Tag: "th" | "td", key: number) => (
    <tr key={key}>{values.map((v, i) => <Tag key={i} className={right.includes(i) ? "r" : undefined}>{v}</Tag>)}</tr>
  );
  return <table><tbody>{row(head, "th", -1)}{rows.map((v, i) => row(v, "td", i))}</tbody></table>;
}

/** How the columns which arrive differ from those of the table, by what becomes of them. */
function Differences({ step }: { step: FlowStep }) {
  const added = (step.new_columns ?? []).map((c) => c.name);
  const found = Object.entries(step.differences ?? {}).filter(([column]) => !added.includes(column));
  const lines: [string, string[]][] = [
    [t("columnNulls"), found.filter(([, v]) => v.incoming === null).map(([column]) => column)],
    [t("columnNotLoaded"), found.filter(([, v]) => v.target === null || v.target === undefined).map(([column]) => column)],
    [t("columnAdded"), added],
    [t("columnTypes"), found.filter(([, v]) => v.incoming !== null && v.target != null).map(([column, v]) => `${column} ${v.incoming} → ${v.target}`)],
  ];
  return (
    <>
      {lines.map(([label, columns]) => columns.length ? <p key={label} className="differences"><b>{label}</b> · {columns.join(", ")}</p> : null)}
    </>
  );
}

export function About({ step }: { step: FlowStep }) {
  const files = Object.values(step.files || {}).flat();
  const stats: [string, number | undefined][] = [[t("now"), step.current], [t("incoming"), step.incoming], [t("afterLoad"), step.after], [t("replaced"), step.replaced || undefined]];
  const option = (name: keyof Options, id: string, label: string, more = {}) => (
    <label>{label}<input id={id} value={flow.options[name]} onChange={(e) => {
      flow.options = { ...flow.options, [name]: e.currentTarget.value };
      redraw();
    }} {...more} /></label>
  );
  const refused = step.state === "error";
  return (
    <div className="pvAbout" tabIndex={0} role="region" aria-label={t("flowAbout")}>
      {(refused ? [] : step.summary || []).map(({ labels, note, tables, edit }: any, i: number) => (
        <section key={i} data-edit={edit || undefined}>
          <p>{note}</p>
          {edit ? <p>{labels.map(([k, v]: string[]) => `${k} ${v}`).join(" · ")}</p> : null}
          {tables.map(([head, rows, right]: any, j: number) => <Table key={j} head={head} rows={rows} right={right} />)}
        </section>
      ))}
      <p className="stats">{stats.filter(([, v]) => v != null).map(([label, v]) => `${label} ${numRows(v!)}`).join(" · ")}</p>
      <Differences step={step} />
      {files.length ? <details><summary>{t("selectedFiles")} ({num(files.length)})</summary>{files.map((path) => <div key={path}>{path}</div>)}</details> : null}
      {refused ? null : <form className="options" onSubmit={(e) => {
        e.preventDefault();
        void calculate(flow.read);
      }}>
        <b>{t("diffOptions")}</b>
        {option("key", "diffKey", t("mergeKeys"))}
        {option("tolerance", "diffTolerance", t("tolerance"), { type: "number", min: 0, step: "any" })}
        {option("against", "diffJob", t("baselineJob"))}
        <button className="bt" id="diffAgain" disabled={!!flow.asking}>{t("flowAgain")}</button>
      </form>}
    </div>
  );
}
