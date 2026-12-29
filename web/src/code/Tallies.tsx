// At the foot of a result: what the new text columns hold. It counts only rows
// which were worked out, and says how many those are.
import { t } from "../core/i18n";
import { num } from "../core/values";
import { tally, type Tally } from "./tally";

export function Tallies({ columns, rows, given, total }: {
  /** The new columns which hold text. */
  columns: string[];
  /** The rows the screen was given. */
  rows: Record<string, unknown>[];
  /** Counts over every row worked out, where the server sends them. */
  given?: Record<string, Tally>;
  total: number;
}) {
  const counted = columns
    .map((name) => ({ name, found: given?.[name] ?? tally(rows.map((row) => row[name])), of: given?.[name] ? total : rows.length }))
    // A column of which every value differs has nothing to count.
    .filter((c) => c.of > 0 && c.found.values[0]?.[1] > 1);
  return (
    <>
      {counted.map(({ name, found, of }) => (
        <p key={name} className="resultTally">
          <b>{name}</b>
          {found.values.map(([value, count]) => (
            <span key={String(value)}>
              {value ?? "NULL"} <b>{num(count)}</b>
            </span>
          ))}
          {found.other > 0 && <span>{t("resultOther", { n: num(found.other) })}</span>}
          <small className="mu">{t(of === total ? "resultOfAll" : "resultOfShown", { n: num(of) })}</small>
        </p>
      ))}
    </>
  );
}
