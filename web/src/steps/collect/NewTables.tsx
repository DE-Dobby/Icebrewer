// What changed in a collect step since its tables were saved, one line each, and
// how to read on. The person chooses; no run of such a step goes on without it.
import { useState } from "react";
import { fill, t } from "../../core/i18n.ts";
import { num } from "../../core/values.ts";

export interface Asked {
  step: string;
  /** Tables which lack what the others hold, and tables removed outside. */
  new: string[];
  lost: string[];
  /** Step names which were not there, and old names to pair them with. */
  steps?: string[];
  old?: string[];
  /** The rows before the present position which a new table would not get. */
  lacks?: Record<string, number | null>;
  /** Tables which only add rows: reading from the start replaces them too. */
  replaces?: { table: string; rows: number | null }[];
  /** All names which are listed, for the answer to send back. */
  shown?: string[];
  /** What reading on from now leaves out: a table without rows, or one which
   * has them up to ``since`` and ``steps`` which would begin at the present. */
  tables?: Record<string, { held: boolean; steps: string[]; added?: boolean; since?: string | null }>;
}
export interface Given {
  new_tables: "from-start" | "from-now";
  /** New step name to the name it had before. */
  was?: Record<string, string>;
  /** What the person saw: the answer counts for that list only. */
  shown?: string[];
}

/** The names a step may have had. */
const before = (x: Asked, step: string) => (x.old ?? []).filter((name) => name !== step);

/** The new step names which may be an old step under another name. */
const renames = (found: Asked[]) =>
  found.flatMap((x) => (x.steps ?? []).map((step) => ({ step, old: before(x, step) }))).filter((x) => x.old.length);

/** One line for each table or step which changed. */
export function askedLines(found: Asked[]) {
  return found.flatMap((x) => {
    const lines = [
      ...x.new.map((table) => ({ name: table, text: fill(t("newTables"), { tables: table }) })),
      ...x.lost.map((table) => ({ name: table, text: fill(t("lostTables"), { tables: table }) })),
      // One which may have had another name is asked about on its own.
      ...(x.steps ?? []).filter((step) => !before(x, step).length).map((step) => ({ name: step, text: fill(t("tablesNewStep"), { step }) })),
    ];
    // Old names with no new step beside them have nothing to be paired with.
    if (!x.steps?.length) lines.push(...(x.old ?? []).map((step) => ({ name: step, text: fill(t("tablesGoneStep"), { step }) })));
    // Such as a table which no step fills any more.
    const said = new Set([...x.new, ...x.lost, ...(x.steps ?? []), ...(x.old ?? [])]);
    lines.push(...(x.shown ?? []).filter((name) => !said.has(name)).map((name) => ({ name, text: fill(t("tablesNotFilled"), { name }) })));
    return lines.length || renames([x]).length ? lines : [{ name: x.step, text: fill(t("tablesOther"), { step: x.step }) }];
  });
}

/** What each table will lack by reading on from now, with the steps paired so far. */
function lacking(found: Asked[], was: Record<string, string>) {
  return found.flatMap((x) => Object.entries(x.tables ?? {}).flatMap(([table, at]) => {
    if (!at.held) {
      const rows = x.lacks?.[table];
      return [{ table, text: fill(t("lacksAll"), { table }) + (rows ? " " + fill(t("tablesLacks"), { rows: num(rows) }) : "") }];
    }
    const unpaired = at.steps.filter((step) => !was[step]);
    if (!unpaired.length) return [];
    return [{ table, text: at.added ? fill(t("lacksStep"), { table, step: unpaired.join(", ") }) : fill(t("lacksAfter"), { table, since: at.since || t("gapUnknown") }) }];
  }));
}

/** What each answer does, and what it takes away, table by table. */
export function AnswerWords({ found, was = {} }: { found: Asked[]; was?: Record<string, string> }) {
  const lost = lacking(found, was);
  return (
    <>
      <p><b>{t("tablesFromStart")}</b> · {t("tablesFromStartSays")}</p>
      {found.flatMap((x) => x.replaces ?? []).map((x) => (
        <p key={x.table} className="warnText" data-replaces={x.table}>
          {x.rows === null ? fill(t("tablesReplacesUncounted"), { table: x.table }) : fill(t("tablesReplaces"), { table: x.table, rows: num(x.rows) })}
        </p>
      ))}
      <p><b>{t("tablesFromNow")}</b> · {t("tablesFromNowSays")}</p>
      {lost.length ? lost.map((x) => <p key={x.table} className="warnText" data-lacks={x.table}>{x.text}</p>)
        : found.some((x) => x.tables) ? <p data-lacks="">{t("lacksNone")}</p> : null}
    </>
  );
}

export interface QuestionProps {
  found: Asked[];
  busy?: boolean;
  pick: (given: Given, opener: HTMLElement) => void;
  cancel?: { id: string; then: () => void };
}

/** The pairing of renamed steps, the list, what the answers do and the answers. */
export function Question({ found, busy, pick, cancel }: QuestionProps) {
  // Nothing is chosen for the person: "" says another step, no entry not said yet.
  const [was, setWas] = useState<Record<string, string>>({});
  const asked = renames(found);
  const waits = asked.some((x) => was[x.step] === undefined);
  const lines = askedLines(found);
  const answer = (new_tables: Given["new_tables"], opener: HTMLElement) => {
    const paired = asked.filter((x) => x.old.includes(was[x.step])).map((x) => [x.step, was[x.step]]);
    const shown = found.flatMap((x) => x.shown ?? []);
    pick({ new_tables, ...(new_tables === "from-now" && paired.length && { was: Object.fromEntries(paired) }), ...(shown.length && { shown }) }, opener);
  };
  return (
    <>
      {asked.map(({ step, old }) => (
        <fieldset key={step} className="tableWas" data-was={step}>
          <legend>{fill(t(old.length > 1 ? "tablesWhich" : "tablesWas"), { step, old: old[0] })}</legend>
          {[...old, ""].map((value) => (
            <label key={value}>
              <input type="radio" name={"was-" + step + (cancel?.id ?? "")} value={value} checked={was[step] === value} onChange={() => setWas({ ...was, [step]: value })} />
              {!value ? t("tablesWasNo") : old.length > 1 ? fill(t("tablesWasOld"), { step: value }) : t("tablesWasYes")}
            </label>
          ))}
        </fieldset>
      ))}
      {lines.length ? (
        <ul className="tableChanges">
          {lines.map((line) => <li key={line.text} data-name={line.name}>{line.text}</li>)}
        </ul>
      ) : null}
      <AnswerWords found={found} was={was} />
      {waits ? <p className="mu" id="tablesFirst">{t("tablesAnswerFirst")}</p> : null}
      <div className="answers">
        {cancel ? <button type="button" className="bt" id={cancel.id} autoFocus onClick={cancel.then}>{t("connCancel")}</button> : null}
        <button type="button" className="bt" data-f="colStep:fromStart" data-given="from-start" disabled={busy || waits} onClick={(e) => answer("from-start", e.currentTarget)}>{t("tablesFromStart")}</button>
        <button type="button" className="bt" data-f="colStep:fromNow" data-given="from-now" disabled={busy || waits} onClick={(e) => answer("from-now", e.currentTarget)}>{t("tablesFromNow")}</button>
      </div>
    </>
  );
}
