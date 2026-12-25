// The rows of one step and view, as the calculation kept them.
import { useEffect, useState } from "react";
import { fill, t } from "../core/i18n";
import { num, typeName } from "../core/values";
import { flow, HEAD, rowsOf } from "./state";

interface Answer { gone?: boolean; error?: string; total: number | null; whole: boolean; columns: { name: string; type: string }[]; rows: (string | null)[][] }

export function Rows({ step, view, old, name }: { step: string; view: string; old: boolean; name: string }) {
  const [got, setGot] = useState<Answer | null>(null), seen = flow.seen;
  useEffect(() => {
    let current = true;
    rowsOf(step, view).then((d) => current && setGot(d), (e) => current && setGot({ error: e.message } as Answer));
    return () => void (current = false);
  }, [step, view, seen]);
  // What was there stays until the next rows have come, so nothing jumps.
  if (!got) return <div className="dockRows" />;
  if (got.gone || got.error) return <p className={got.error ? "error" : "mu"}>{got.error || t("flowGone")}</p>;
  const more = got.total === null ? "" : got.total > got.rows.length ? fill(t("dockMore"), { n: num(got.total - got.rows.length) }) : "";
  return (
    <div className={old ? "dockRows old" : "dockRows"} tabIndex={0} role="region" aria-label={name}>
      <table>
        <caption>{name}</caption>
        <thead>
          <tr>{got.columns.map((c) => <th key={c.name} scope="col">{c.name}<small title={got.whole ? c.type : t("flowHeadType")}>{typeName(c.type)}{got.whole ? "" : "?"}</small></th>)}</tr>
        </thead>
        <tbody>
          {got.rows.map((row, i) => <tr key={i}>{row.map((v, j) => <td key={j} className={v === null ? "none" : undefined}>{v ?? "NULL"}</td>)}</tr>)}
        </tbody>
      </table>
      {!got.rows.length && !old && view === "rows" && !flow.steps[step]?.columns_only ? <p className="mu">{flow.steps[step]?.whole ? t("flowNoRows") : fill(t("flowHeadNoRows"), { n: num(HEAD) })}</p> : null}
      {more && <p className="mu">{more}</p>}
    </div>
  );
}
