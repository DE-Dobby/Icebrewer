// The words a card says about a step's settings (conditions.html condWords,
// tidy.html tidySummary, table-step.html loadWords, index.html warningText,
// assist.html pairRows).
import { fill, t } from "../core/i18n.ts";
import { num, sqlName } from "../core/values.ts";

export function condWords(sql: string) {
  const col = '"((?:[^"]|"")*)"',
    day = "\\$run_date";
  const from = `(${day}(?: - INTERVAL '(\\d+) DAY')?|CAST\\(date_trunc\\('month', ${day}\\) AS DATE\\))`;
  const words = (name: string, start: string, n?: string) => {
    name = name.replaceAll('""', '"');
    if (start.startsWith("CAST")) return name + ": " + t("rdMonth");
    return n === undefined ? name + " = " + t("rdName") : name + ": " + fill(t("rdLastDays"), { n: Number(n) + 1 });
  };
  return sql
    .replace(new RegExp(`\\(${col} >= ${from} AND "\\1" < ${day} \\+ INTERVAL '1 DAY'\\)`, "g"), (_, name, start, n) => words(name, start, n))
    .replace(new RegExp(`${col} BETWEEN ${from} AND ${day}`, "g"), (_, name, start, n) => words(name, start, n))
    .replace(new RegExp(`${col} = ${day}(?!\\w)`, "g"), (_, name) => words(name, "$run_date"));
}

export function tidyWords(n: { build?: any }) {
  const build = n.build || { edits: [], add: [] },
    kept = build.edits.filter((e: any) => !e.drop);
  const counts: [number, string][] = [
    [kept.filter((e: any) => e.name !== e.from).length, t("tidyRenamed")],
    [kept.filter((e: any) => e.type).length, t("tidyRetyped")],
    [build.edits.length - kept.length, t("tidyLeft")],
    [build.add.length, t("tidyAdded")],
  ];
  return (
    counts
      .filter(([v]) => v)
      .map(([v, text]) => fill(text, { n: num(v) }))
      .join(", ") || t("tidyUnchanged")
  );
}

export function loadWords(n: any, keys: (n: any) => string[]) {
  const mode = n.c[1][1];
  if (mode === "upsert") {
    const column = n.byGroup ? n.c[3][1] : keys(n).join(", ");
    return (n.byGroup ? t("tbByGroup") : t("tbByKey")) + (column ? " · " + column : "");
  }
  if (mode === "replace_from") return t("colReplaceMode", { column: n.replaceColumn ?? "" }).trim();
  if (mode === "replace_date") return t("rdReplaceCard") + (n.dateColumn ? " · " + n.dateColumn : "");
  return mode === "append" ? t("tbAppendOnly") : mode === "overwrite" ? t("tbOverwrite") : mode === "create" ? t("tbCreate") : mode;
}

export function joinedWords(pairs: [string, string][]) {
  return pairs
    .filter(([a, b]) => a.trim() && b.trim())
    .map(([a, b]) => (a === b ? a : a + " = " + b))
    .join(", ");
}

// Written out whole: the page is sent only the sentences whose key stands in it.
const NEW_FILES = ["newFilesJoin", "newFilesTotal", "newFilesUnion", "newFilesDedupe", "newFilesReplaceBy", "newFilesSplit", "newFilesKey", "newFilesQuery", "newFilesPython"] as const;

export function warningText(account: any, w: any): string {
  if (w.kind === "rawAppend") return t("rawAppend");
  if (w.kind === "checkWarned") return t("checkWarned", { table: w.table });
  if (w.kind === "dayThere") return t("dayThere", { table: w.table, date: w.date, job: w.job, twice: w.twice });
  if (w.kind === "emptied") return t("emptied").replace(/\{(\w+)\}/g, (_, name) => w[name]);
  // The server's sentence names a command; here the screen has its own.
  if (w.kind === "collectEdited") return t("collectEditedScreen", { step: w.step, position: w.position });
  if (w.kind === "collectLacks") return t("collectLacks", { step: w.step, count: num(w.count) });
  if (w.kind === "tableOptionsIgnored") return t("tableOptionsIgnored");
  const newFiles = NEW_FILES.find((key) => key === w.kind);
  if (newFiles) return t(newFiles, { step: w.step });
  if (w.kind === "addedColumns") return t("addedColumns") + " · " + w.columns.join(", ");
  if (w.kind === "widenedColumns") return t("widenedColumns") + " · " + w.columns.join(", ");
  if (w.kind === "emptyColumns") return t("emptyColumns") + " · " + w.columns.join(", ");
  if (w.kind === "filledNull") return t("filledNull") + " · " + w.columns.join(", ");
  if (w.kind === "newColumns") return t("newColumns") + " · " + w.columns.join(", ");
  if (w.kind === "newColumnsLeftOut") return t("newColumnsLeftOut") + " · " + w.columns.join(", ");
  if (w.kind === "manyPartitions") return t("manyPartitions") + " · " + num(w.count);
  // A kind of a newer server, said as it is and not as rows which multiplied.
  if (w.kind !== "dropped" && w.kind !== "multiplied") return t("warning") + " · " + w.kind;
  const rows = (n: number) => num(n) + (n === 1 ? t("row") : t("rows"));
  const parts: string[] =
    w.kind === "dropped"
      ? [t("dropped"), rows(account.dropped)]
      : [
          t("multiplied"),
          ...(["added_left", "added_right"] as const)
            .filter((k) => account[k])
            .map((k) => (k === "added_left" ? t("added_left") : t("added_right")) + " " + rows(account[k])),
        ];
  if (w.keys?.length) parts.push(t("exampleKeys"), w.keys.map(String).join(", "));
  return parts.join(" · ");
}

/** What a record says of the file a step read. `key` is the step. */
export function fileNotes(account: any, key: string): string[] {
  const said: string[] = [];
  if (account?.unreadable_ignored) said.push(t("unreadableIgnored"));
  const name: string | undefined = account?.wrapped_list;
  if (name) {
    const quoted = /^[a-z_][a-z_0-9]*$/.test(name) ? name : sqlName(name);
    said.push(t("wrappedList", { field: name, query: `SELECT unnest(${quoted}) AS item FROM ${key}` }));
  }
  return said;
}
