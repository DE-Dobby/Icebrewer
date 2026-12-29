// What is asked before a job starts, wherever its button stands.
import type { AppendRisk } from "../api/types.ts";
import { t } from "../core/i18n.ts";

/** Whether to go on although the job would append the same content again.
 * The question is asked again where the input changed while it was open. */
export async function repeatsAgreed(check: () => Promise<AppendRisk>) {
  let risk = await check(),
    changed = false;
  while (changed || risk.repeated_appends.length) {
    const tables = risk.repeated_appends.map(table => `${table} (${risk.repeated_files[table].join(", ")})`);
    const warning = tables.length ? t("sameContent", { tables: tables.join(", ") }) : "";
    if (!confirm((changed ? t("inputChanged") + " " : "") + warning)) return false;
    const current = await check();
    if (current.input_revision === risk.input_revision) break;
    risk = current;
    changed = true;
  }
  return true;
}
