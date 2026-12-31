// What one round of a collect step gave when it was tried. Nothing is written.
import { useState } from "react";
import { exactType, isNumber, ResultHead, seconds } from "../../code/parts";
import { t } from "../../core/i18n";
import { num, typeName } from "../../core/values";
import { edit, state } from "../../core/store";
import { replaceColumns } from "../../core/feed";
import type { Try } from "../python/state";
import { Value } from "./Position";

export function CollectResult({ tried, current }: { tried?: Try; current: boolean }) {
  const [shown, setShown] = useState(0);
  if (!tried) return <><p className="sqlSummary">{t("sqlStepNotRun")}</p><p className="mu">{t("colTryCalls")}</p></>;
  if (tried.running) return <p role="status">{t("colCalling")}</p>;
  const data = tried.data;
  if (!data || data.error) return null;
  if (data.stopped === true && !data.tables) return <p className="mu">{t("runStoppedStep")}</p>;
  const tables = data.tables ?? [];
  const table = tables[Math.min(shown, tables.length - 1)];
  const read = tables.reduce((sum, x) => sum + x.row_count, 0);
  const removed = tables.flatMap((x) => (x.targets ?? []).filter((y) => !!y.removes));
  return (
    <>
      <ResultHead
        title={t("result")}
        chips={[t(data.stopped ? "colReadFirst" : "colReadRows", { rows: num(read) })]}
        end={tried.seconds === undefined ? null : seconds(tried.seconds)}
      />
      {!current && <p className="mu">{t("colOld")}</p>}
      {tables.length > 1 && (
        <div className="colTabs" role="tablist">
          {tables.map((x, i) => (
            <button key={x.name} type="button" role="tab" data-f={"colStep:tab:" + x.name} aria-selected={x === table} onClick={() => setShown(i)}>
              <b>{x.name}</b> {t("colRows", { rows: num(x.row_count) })}
            </button>
          ))}
        </div>
      )}
      {data.replace_from != null && <Needs tables={tables} value={data.replace_from} />}
      {table && (
        <div className="sqlTable" tabIndex={0}>
          <table>
            <thead><tr>{table.columns.map((c) => <th key={c.name} className={isNumber(c.type) ? "num" : undefined} title={exactType(c.type)}>{c.name}<small className="mu">{typeName(c.type)}</small></th>)}</tr></thead>
            <tbody>{table.rows.slice(0, 20).map((row, i) => (
              <tr key={i}>{table.columns.map((c) => <td key={c.name} className={isNumber(c.type) ? "num" : undefined}>{row[c.name] == null ? "" : typeof row[c.name] === "object" ? JSON.stringify(row[c.name]) : String(row[c.name])}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {data.position && (
        <div className="colCard" data-state="try">
          <p className="colHead"><b>{t("colWillRemember")}</b><span className="colState" data-state="unsaved">{t("colUnsaved")}</span></p>
          <Value label={data.position.label} value={data.position.value} />
          {data.position.more && <p className="mu colNote">{t("colMoreLeft")}</p>}
        </div>
      )}
      {data.replace_from != null && removed.length > 0 && (
        <div className="colCard">
          <p className="colHead"><b>{t("colWillRemove")}</b></p>
          <p className="mu colNote">{t("colRemoveFrom", { value: String(data.replace_from) })} · {removed.map((x) => x.table + " " + t("colRows", { rows: num(x.removes!) })).join(", ")}</p>
        </div>
      )}
      {data.output && (
        <>
          <p><b>{t("colOutput")}</b></p>
          <pre className="colOut" tabIndex={0}>{data.output}</pre>
        </>
      )}
    </>
  );
}

/** The code replaces rows from a value on: the tables which take them say so. */
function Needs({ tables, value }: { tables: NonNullable<NonNullable<Try["data"]>["tables"]>; value: unknown }) {
  const lacking = tables.flatMap((given) =>
    (given.targets ?? []).flatMap((to) =>
      Object.values(state.N)
        .filter((n) => n.t === "load" && n.c[0][1] === to.table && (n.c[1][1] !== "replace_from" || !n.replaceColumn))
        .map((n) => ({ n, columns: replaceColumns(given.columns, value) })),
    ),
  );
  if (tables.some((x) => x.targets?.length) && !lacking.length) return null;
  const unset = lacking.filter((x) => x.n.c[1][1] !== "replace_from");
  const set = () => edit(() => {
    for (const { n, columns } of unset) {
      n.c[1][1] = "replace_from";
      if (!n.replaceColumn && columns.length === 1) n.replaceColumn = columns[0];
    }
  });
  return (
    <p className="colNeeds" role="status">
      {t(lacking.length && !unset.length ? "colNeedsColumn" : "colNeedsMode")}
      {unset.length > 0 && <button type="button" className="bt" data-f="colStep:setMode" onClick={set}>{t("colSetMode")}</button>}
    </p>
  );
}
