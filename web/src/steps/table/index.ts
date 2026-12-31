// The Serve step's panel joins the editor.
import { t } from "../../core/i18n";
import { onStale } from "../../core/server";
import { forgetOwners } from "../../core/owners";
import { checkNewTables } from "../../core/session";
import { redraw, selectStep, use, state } from "../../core/store";
import { registerStep, type Field } from "../../editor/registry";
import { host } from "./host";
import { LoadPanel, pending } from "./LoadPanel";
import { conversionColumn, goneLimit, type TableStep } from "./model";

export function registerTable() {
  host.data.subscribe(redraw);
  // A run or a restore may have created or changed tables.
  // As on the old page, only a run or a restore drops the catalog and what was chosen here.
  onStale((tables) => {
    if (!tables) {
      // The old page asked for a catalog it could not read again when it drew the panel again.
      const { catalog } = host.data;
      if (catalog.error) void host.data.loadCatalog(true);
      return;
    }
    // Reading the input computes it, so it is asked again only here, not on focus, save or preview.
    host.data.oldIncoming();
    host.data.changed();
    forgetOwners();
    for (const n of Object.values(state.N)) if (n.t === "load") {
      // One which is still to be made stays so: it is asked about again.
      if (n.tableKind !== "new") n.tableKind = undefined;
      n.typingTable = false;
    }
  });
  onStale((tables) => { if (tables) void checkNewTables(); });
  registerStep("load", {
    Panel: LoadPanel,
    problem(_key, n) {
      const message = host.data.nameProblem(n.c[0][1]);
      // The panel has one of the two, also where only the catalog says the table is new.
      if (message) return { selector: '#newName, [data-c="0"]', message };
      if (n.c[1][1] === "upsert" && n.removeMissing && !goneLimit(n.removeMissing))
        return { selector: "[data-limit]", message: t("tbGoneBadLimit") };
    },
    fields(_key, n) {
      const [schema, ...rest] = n.c[0][1].split("."), empty = !n.c[0][1].trim() || n.c[0][1].endsWith(".");
      const at = n.tableKind !== "new" ? '[data-c="0"]' : rest.length && schema ? "#newName" : "#newSchema";
      // A new table is named by two boxes, a schema and a name. Both are required.
      const mark = n.tableKind !== "new" ? undefined : at === "#newName" ? "#newSchema" : "#newName";
      const list: Field[] = [{ at, label: n.c[0][0], empty, mark }];
      if (n.c[1][1] === "upsert")
        for (const i of n.byGroup ? [2, 3] : [2])
          list.push({ at: `[data-pick="${i}"]`, label: n.c[i][0], empty: !n.c[i][1].trim(), tag: `[data-columns="${i}"] .tsField` });
      if (n.c[1][1] === "replace_date")
        list.push({ at: '[data-pick="day"]', label: t("rdDateColumn"), empty: !n.dateColumn, tag: 'label[for="tsDay"]' });
      return list;
    },
  });
}

/** For the card of a failed step: open what mends it. False when the panel has nothing for it. */
export function tableRepair(key: string) {
  const n = state.N[key] as unknown as TableStep & { record?: { error?: string }; error?: string; previousError?: string };
  if (n.t !== "load") return false;
  const create = n.c[1][1] === "create";
  const column = create ? undefined : conversionColumn(n.record?.error || n.error || n.previousError);
  if (!create && !column) return false;
  if (create) n.repair = true;
  Object.assign(pending, { key, column, repair: create });
  selectStep(key);
  use();
  return true;
}
