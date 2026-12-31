// One changed step before and after: its settings, and on request its rows.
// No rows of an old version are kept, so they are worked out from the data of today.
import { useState } from "react";
import { fill, lang, t } from "../core/i18n.ts";
import { can } from "../core/can.ts";
import { ask } from "./api.ts";
import { Sign } from "./Sign.tsx";
import { kindOf, moment, settingLabel, settingWords, stepLabel } from "./model.ts";
import type { Changed, RowSide, StepRows } from "./types.ts";
import { useAction } from "./useAction.ts";

const number = (value: number) => value.toLocaleString("en-US");
const NUMBER = /int|float|double|decimal/i;
/** A join keeps the matching rows and, by its kind, the others of one side or both. */
function Circles({ how }: { how: string }) {
  const [left, right] = [how === "left" || how === "full", how === "right" || how === "full"];
  return (
    <svg className="hsVenn" viewBox="0 0 44 28" aria-hidden="true">
      {left && <circle className="fill" cx="16" cy="14" r="12" />}
      {right && <circle className="fill" cx="28" cy="14" r="12" />}
      <path className="fill" d="M22 3.6a12 12 0 0 1 0 20.8a12 12 0 0 1 0-20.8z" />
      <circle cx="16" cy="14" r="12" />
      <circle cx="28" cy="14" r="12" />
    </svg>
  );
}

function why(side: RowSide) {
  if (side.state === "none") return t("histStepNotThere");
  if (side.state === "memory") return t("histRowsMemory");
  if (side.state === "busy") return t("histRowsBusy");
  if (side.state === "deferred") return t("histRowsDeferred");
  if (side.why === "code") return fill(t("histRowsCode"), { file: side.file! });
  return fill(t("histRowsError"), { step: side.step ?? "", error: side.error ?? "" }).replace(/^: /, "");
}

function Value({ value, type }: { value: string | null; type: string }) {
  if (value === null || value === "") return <td className="empty">{t("histEmptyValue")}</td>;
  return <td className={NUMBER.test(type) ? "num" : ""} title={value}>{value}</td>;
}

/** The rows of one side. `rows` has null where the other side has a row and this one not. */
function Table({ columns, rows, changed, marks, side }: {
  columns: { name: string; type: string }[];
  rows: ((string | null)[] | null)[];
  changed: Set<string>[];
  marks: string[];
  side: "before" | "after";
}) {
  return (
    <div className="hsTable">
      <table>
        <thead>
          <tr>{columns.map((c) => <th key={c.name} className={NUMBER.test(c.type) ? "num" : ""}>{c.name}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, i) => row ? (
            <tr key={i} className={marks[i] === "same" ? "" : marks[i]}>
              {columns.map((c, j) => changed[i]?.has(c.name)
                ? <td key={c.name} className={"differs" + (NUMBER.test(c.type) ? " num" : "")}>{row[j] ?? t("histEmptyValue")}</td>
                : <Value key={c.name} value={row[j]} type={c.type} />)}
            </tr>
          ) : (
            <tr key={i} className="missing">
              <td colSpan={columns.length || 1}>{side === "before" ? t("histRowNotYet") : t("histRowGone")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Step({ job, step, names, before, after, when, onBack }: {
  job: string;
  step: Changed;
  /** The names of the steps of both versions, by their ids. */
  names: Record<string, string>;
  /** The record before, and the record after or "now". */
  before: string;
  after: string;
  when: string | null;
  onBack: () => void;
}) {
  const [found, setFound] = useState<StepRows | null>(null);
  const { busy, error, act } = useAction(() => {});
  const show = (read: "auto" | "head") =>
    act("rows", async () => setFound(await ask<StepRows>("rows", { job, before, after, step: step.id, before_step: step.before_id, read })));

  const settings = step.settings.filter((s) => s.setting !== "name");
  const count = settings.length + step.code.length;
  const join = step.type === "join" ? settings.find((s) => s.setting === "how") : undefined;
  const match = found?.match;
  const changed: Set<string>[] = [];
  if (match && found) {
    for (const row of match.rows) {
      const differ = new Set<string>();
      if (row.mark === "changed") {
        const old = Object.fromEntries(found.before.columns!.map((c, i) => [c.name, row.before![i]]));
        found.after.columns!.forEach((c, i) => c.name in old && old[c.name] !== row.after![i] && differ.add(c.name));
      }
      changed.push(differ);
    }
  }
  const total = (side: RowSide) => side.total == null ? null : side.total;
  const more = found && total(found.before) !== null && total(found.after) !== null ? total(found.after)! - total(found.before)! : 0;
  const deferred = found && [found.before, found.after].some((s) => s.state === "deferred");

  const card = (name: "before" | "after") => {
    const side = found?.[name];
    return (
      <section className={"hsSideCard " + name} aria-label={name === "before" ? t("histBefore") : t("histAfter")}>
        <h4>
          {name === "before" ? t("histBefore") : t("histAfter")}
          {when && <small>{fill(t(name === "before" ? "histUntil" : "histSince"), { when: moment(when, lang()) })}</small>}
        </h4>
        <div className="hsValues">
          {join && <Circles how={String(join[name] ?? "inner").toLowerCase()} />}
          <dl>
            {settings.map((setting) => (
              <div key={setting.setting}>
                <dt>{settingLabel(step.type, setting.setting)}</dt>
                <dd>{setting.lines
                  ? setting.lines.filter((l) => l.op !== (name === "before" ? "added" : "removed")).map((l) => l.text).join("\n")
                  : settingWords(step.type, setting.setting, setting[name], names)}</dd>
              </div>
            ))}
            {!!step.code.length && <div><dt>{t("histCode")}</dt><dd>{step.code.join(", ")}</dd></div>}
          </dl>
          {side && total(side) !== null && (
            <b className="hsCount">
              {fill(t("histRowCount"), { count: number(total(side)!) })}
              {name === "after" && more !== 0 && <small>{fill(t("histRowCount"), { count: (more > 0 ? "+" : "−") + number(Math.abs(more)) })}</small>}
            </b>
          )}
        </div>
        {side && side.state !== "ok" && <p className={side.state === "none" ? "hsNote" : "hsWarn"}>{why(side)}</p>}
        {side?.state === "ok" && (match ? (
          <Table side={name} columns={side.columns!} rows={match.rows.map((r) => r[name])} marks={match.rows.map((r) => r.mark)} changed={changed} />
        ) : (
          <Table side={name} columns={side.columns!} rows={side.rows ?? []} marks={[]} changed={[]} />
        ))}
      </section>
    );
  };

  const kind = kindOf(step.type);
  return (
    <div className="hsStep">
      <div className="hsStepHead">
        <button type="button" className="bt" onClick={onBack}>↩ {t("histToFlow")}</button>
        {kind && <Sign kind={kind} />}
        <b title={stepLabel(step)}>{stepLabel(step)}</b>
        <span className="mu">{count ? fill(t("histSettingsChanged"), { count }) : t("histRenamed")}</span>
      </div>
      {can("changes_rows") && <div className="hsRowsBar">
        <button type="button" className="bt" disabled={!!busy} onClick={() => show("auto")}>
          {busy ? t("histWorking") : found ? t("histRowsAgain") : t("histShowRows")}
        </button>
        {deferred && <button type="button" className="bt" disabled={!!busy} onClick={() => show("head")}>{t("histReadFirst")}</button>}
        <span className="mu">{t("histTodaysData")}</span>
      </div>}
      {error && <p className="hsError" role="alert">{error}</p>}
      {match && (
        <p className="hsMatch" role="status">
          {fill(t("histMatched"), { key: match.key.join(", "), added: number(match.counts.added), removed: number(match.counts.removed), changed: number(match.counts.changed) })}
        </p>
      )}
      {found && !match && found.before.state === "ok" && found.after.state === "ok" && <p className="hsNote">{t("histUnmatched")}</p>}
      {found && [found.before, found.after].some((s) => s.state === "ok" && !s.whole) && <p className="hsNote">{t("histRowsPart")}</p>}
      <div className="hsSides">
        {card("before")}
        <span className="hsArrow" aria-hidden="true">→</span>
        {card("after")}
      </div>
    </div>
  );
}
