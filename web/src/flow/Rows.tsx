// The rows of one step and view, as the calculation kept them.
import { Empty, figure } from "../core/figure";
import { useEffect, useState } from "react";
import { ruleLabel } from "../core/checks";
import { fill, t } from "../core/i18n";
import { num, typeName } from "../core/values";
import { HEAD, rowsOf, seenOf, stepOf, type Rows as Answer } from "./state";

const numeric = (type: string) => /^(u?int|float|double|decimal|long)/.test(type);
const said: Record<string, () => string> = { added: () => t("diffAdded"), changed: () => t("diffChanged"), removed: () => t("deleted") };

/** A line of small facts under the name of a column. */
function fact(c: Answer["columns"][number]) {
  const f = c.facts;
  if (!f) return "";
  const written = (v: string) => (numeric(c.type) ? figure(c.name, v) : v);
  const said = f.range ? <>{written(f.range[0])}{f.range[0] === f.range[1] ? "" : <> ~ {written(f.range[1])}</>}</>
    : f.top ? f.top[0] + " " + num(f.top[1])
    : f.distinct ? fill(t("factKinds"), { n: num(f.distinct) }) : null;
  const none = f.empty ? fill(t("factEmpty"), { n: num(f.empty) }) : said ? null : t("factFull");
  return <small className="fact">{said}{said && none ? " · " : ""}{none}</small>;
}

function Head({ c, whole, facts }: { c: Answer["columns"][number]; whole: boolean; facts?: boolean }) {
  const type = typeName(c.type) + (whole ? "" : "?");
  const news = c.gone ? t("flowColumnGone") : c.was === null ? t("flowColumnNew") : c.was ? `${typeName(c.was)} → ${type}` : "";
  return (
    <th scope="col" className={numeric(c.type) ? "r" : undefined} title={`${c.name} · ${c.type}${whole ? "" : " · " + t("flowHeadType")}`}>
      {c.name} <small className={news ? "news" : undefined}>{news || type}</small>
      {facts ? fact(c) : null}
    </th>
  );
}

export function Rows({ step, view, name, facts }: { step: string; view: string; name: string; facts?: boolean }) {
  const [got, setGot] = useState<Answer | null>(null), seen = seenOf(step);
  useEffect(() => {
    let current = true;
    rowsOf(step, view, seen).then((d) => current && setGot(d), (e) => current && setGot({ error: e.message } as Answer));
    return () => void (current = false);
  }, [step, view, seen]);
  // What was there stays until the next rows have come, so nothing jumps.
  if (!got) return <div className="pvRows" />;
  if (got.gone || got.error) return <div className="pvRows"><p className={got.error ? "error" : "mu"}>{got.error || t("flowGone")}</p></div>;
  // Which value changed may stand far to the right.
  const { marks, was } = got, state = stepOf(step), wide = got.columns.length > 10;
  const more = got.total === null ? 0 : got.total - got.rows.length;
  const none = view === "changes" ? t("flowNoChanges") : state?.columns_only ? "" : got.whole ? t("flowNoRows") : fill(t("flowHeadNoRows"), { n: num(HEAD) });
  return (
    <div className="pvRows" tabIndex={0} role="region" aria-label={name}>
      <table>
        <caption>{name}</caption>
        <thead>
          <tr>
            {marks && got.rows.length ? <th scope="col">{t(view === "failed" ? "flowRule" : "flowChange")}</th> : null}
            {got.columns.map((c) => <Head key={c.name} c={c} whole={got.whole} facts={facts} />)}
          </tr>
        </thead>
        <tbody>
          {got.rows.map((row, i) => (
            <tr key={i} data-mark={marks?.[i]}>
              {marks ? <td><span className="pvMark">{said[marks[i]]?.() ?? ruleLabel(marks[i])}</span>{wide && was?.[i] ? <small> {Object.keys(was[i]!).map((j) => got.columns[+j].name).join(", ")}</small> : null}</td> : null}
              {row.map((v, j) => {
                const before = was?.[i], changed = !!before && j in before;
                const now = v === null ? <Empty /> : numeric(got.columns[j].type) ? figure(got.columns[j].name, v) : v;
                return (
                  <td key={j} className={[numeric(got.columns[j].type) ? "r" : "", changed ? "changed" : "", v === null ? "empty" : ""].filter(Boolean).join(" ") || undefined} title={v !== null && v.length > 40 ? v : undefined}>
                    {changed ? <><s>{before[j] == null ? <Empty /> : numeric(got.columns[j].type) ? figure(got.columns[j].name, before[j]) : before[j]}</s> <b>{now}</b></> : now}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {!got.rows.length && none ? <p className="mu">{none}</p> : null}
      {more > 0 ? <p className="mu">{fill(t("flowMore"), { n: num(more), shown: num(got.rows.length) })}</p> : null}
    </div>
  );
}
