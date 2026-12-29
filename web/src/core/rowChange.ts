// What a step did to the rows or the columns of its first input, as the flow
// says it under the step: "−138", or "+1 column" where the rows are as many.
import { num } from "./values.ts";

export interface Counts { rows?: number; columns?: number }
export interface ChangeWords { rows: string; columnsOne: string; columns: string }

/** Steps whose rows and columns are those of their first input, changed. The
 * rows of a summary, of a union or of a table are not to be compared. */
const COMPARED = ["filt", "dd", "join", "cols", "sql", "py"];

/** Empty where a count is not known or nothing changed. `alone` is where no
 * row count stands before it, so a change of rows names what it counts. */
export function rowChange(kind: string, own: Counts | undefined, input: Counts | undefined, words: ChangeWords, alone = false): string {
  if (!COMPARED.includes(kind) || own?.rows == null || input?.rows == null) return "";
  const signed = (n: number) => (n > 0 ? "+" : "−") + num(Math.abs(n));
  const rows = own.rows - input.rows;
  if (rows) return alone ? words.rows.replace("{n}", () => signed(rows)) : signed(rows);
  // A filter and Remove duplicates take no column away.
  if (kind === "filt" || kind === "dd" || own.columns == null || input.columns == null) return "";
  const columns = own.columns - input.columns;
  if (!columns) return "";
  return (Math.abs(columns) === 1 ? words.columnsOne : words.columns).replace("{n}", () => signed(columns));
}
