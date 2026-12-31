// A step which makes a "new table" must not meet one which is there and which
// this job has never written: its first run would replace another's rows.
// What the server says of such a table is kept here, so that the checks of a
// step, which cannot wait, can read it.
import { fill, t } from "./i18n.ts";
import type { Step } from "./types.ts";

export interface Owners { exists: boolean; mine: boolean; writers: string[] }

const known = new Map<string, Owners>();
export const learnOwners = (table: string, found: Owners) => void known.set(table, found);
export const forgetOwners = () => known.clear();

/** The step is set to make a table, and the name is typed. */
export const makesNew = (n: Step) => n.t === "load" && n.tableKind === "new" && !!n.c[0][1].includes(".") && !n.c[0][1].endsWith(".");

/** What is said of a step whose new table is another's. Undefined where it may run. */
export function takenTable(n: Step): string | undefined {
  if (!makesNew(n)) return;
  const table = n.c[0][1], found = known.get(table);
  if (!found?.exists || found.mine) return;
  return found.writers.length
    ? fill(t("newTableTakenBy"), { table, jobs: found.writers.join(", ") })
    : fill(t("newTableTaken"), { table });
}
