import { fill, t } from "../../core/i18n.ts";

/** A table which lacks rows, as the engine keeps it until it is built anew. */
export interface Gap {
  held: boolean;
  since?: string | null;
  /** Of an older run: its table was built anew by a later one. */
  rebuilt?: boolean;
}
export const gapText = (gap: Gap, table: string) =>
  gap.held ? fill(t("gapAfter"), { table, since: gap.since || t("gapUnknown") }) : fill(t("gapBefore"), { table });
