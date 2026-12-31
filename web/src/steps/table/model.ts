// The table of a Collect or Serve step: how incoming columns map onto it, what
// the finder lists, and what the columns dialog writes back into the step.
import { t, type Key } from "../../core/i18n.ts";

export const TABLE_TYPES = ["boolean", "int", "long", "float", "double", "decimal", "date", "timestamp", "timestamptz", "time", "string", "binary"];
export const COMPRESSIONS = ["zstd", "snappy", "gzip", "lz4", "none"];
export const tbType = (value: unknown) => String(value ?? "").replace(/\s+/g, "");

export type Entry = { from?: string; type?: string; required?: boolean; [other: string]: unknown };
export type Options = { partition?: string[]; sort?: string[]; compression?: string; [other: string]: unknown };
export type Pending = { source: string; name: string; include: boolean; kind: string; p: string; s: string; required: boolean };
export type TableStep = {
  t: string; n: string; c: [string, string][];
  columns?: Record<string, Entry>; skip?: string[]; table_options?: Options; pendingColumns?: Pending[];
  byGroup?: boolean; removeMissing?: string | boolean; dateColumn?: string; defaultTitle?: boolean;
  newColumns?: string;
  replaceColumn?: string;
  maxBack?: number | string;
  tableKind?: "existing" | "new"; typingTable?: boolean; repair?: boolean;
};
export type Incoming = { name: string; type: string; example?: unknown; into?: string[]; converted?: string[] };
export type Column = { name: string; type: string; required?: boolean };
/** The old page's readers of a comma-separated list of names, and its map without a prototype. */
export type Words = {
  columnsFrom: (text: string) => (string | { invalidQuote: string })[];
  columnText: (names: string[]) => string;
  nameMap: <T>(entries: [string, T][]) => Record<string, T>;
  num: (n: number) => string;
};

export const keyNames = (n: TableStep, w: Words) =>
  n.c[2][1] ? (w.columnsFrom(n.c[2][1]).filter((x) => typeof x === "string" && x) as string[]) : [];

export function loadWords(n: TableStep, w: Words) {
  const mode = n.c[1][1];
  if (mode === "upsert") {
    const column = n.byGroup ? n.c[3][1] : keyNames(n, w).join(", ");
    return (n.byGroup ? t("tbByGroup") : t("tbByKey")) + (column ? " · " + column : "");
  }
  if (mode === "replace_from") return t("colReplaceMode", { column: n.replaceColumn ?? "" }).trim();
  if (mode === "replace_date") return t("rdReplaceCard") + (n.dateColumn ? " · " + n.dateColumn : "");
  const names: Record<string, Key> = { append: "tbAppendOnly", overwrite: "tbOverwrite", create: "tbCreate" };
  return names[mode] ? t(names[mode]) : mode;
}

export type Mapped = {
  source: string; incoming: string; example: unknown; include: boolean; missing?: boolean;
  name: string; entry: Entry | undefined; type: string; required: boolean | undefined;
};

/** Incoming columns as the job maps them onto table columns. */
export function mappedColumns(n: TableStep, incoming: Incoming[]): Mapped[] {
  const entries = Object.entries(n.columns || {}), skip = n.skip || [];
  const used = new Set<string>();
  const rows: Mapped[] = incoming.map((c) => {
    const found = entries.find(([name, v]) => (v?.from ?? name) === c.name);
    const name = found ? found[0] : c.name, entry = found?.[1];
    if (found) used.add(found[0]);
    return {
      source: c.name, incoming: tbType(c.type), example: c.example ?? "", include: !skip.includes(c.name),
      name, entry, type: tbType(entry?.type ?? c.type), required: entry?.required,
    };
  });
  for (const [name, entry] of entries)
    if (!used.has(name))
      rows.push({
        source: entry?.from ?? name, missing: true, incoming: "", example: "", include: true, name, entry,
        type: tbType(entry?.type), required: entry?.required,
      });
  return rows;
}

/** A run stops on a column which the job names and the rows do not have. */
export function notArriving(n: TableStep, incoming: Incoming[]) {
  const names = new Set(incoming.map((c) => c.name));
  return [...new Set([...Object.entries(n.columns || {}).map(([name, v]) => v?.from ?? name), ...(n.skip || [])])].filter(
    (name) => !names.has(name),
  );
}

export function compareTable(n: TableStep, incoming: Incoming[], table: Column[]) {
  const rows = mappedColumns(n, incoming).filter((r) => r.include && !r.missing);
  const byName = new Map(rows.map((r) => [r.name, r]));
  const bad: string[] = [];
  // A run also converts every column of a step which has table settings.
  const converting = !!(n.columns || n.skip || n.table_options);
  const found = new Map(incoming.map((c) => [c.name, c]));
  for (const column of table) {
    const row = byName.get(column.name), type = tbType(column.type);
    if (!row) {
      bad.push(column.name);
      continue;
    }
    const { into, converted } = found.get(row.source) || ({} as Incoming);
    const taken = (list?: string[]) => !list || list.includes(column.name);
    if (row.entry?.type ? tbType(row.entry.type) !== type || !(row.incoming === type || taken(converted)) : !taken(converting ? converted : into))
      bad.push(column.name);
    byName.delete(column.name);
  }
  return [...bad, ...byName.keys()];
}

/** The incoming columns, under their table names, which the table does not have.
 * None while a column of the table does not arrive: that looks like a rename. */
export function gainedColumns(n: TableStep, incoming: Incoming[], table: Column[]) {
  const held = new Set(table.map((c) => c.name));
  const rows = mappedColumns(n, incoming), arriving = new Set(rows.filter((r) => !r.missing).map((r) => r.name));
  if (table.some((c) => !arriving.has(c.name))) return [];
  return rows.filter((r) => r.include && !r.missing && !held.has(r.name)).map((r) => r.name);
}

export const splitName = (value: string): [string, string] => {
  const at = value.lastIndexOf(".");
  return at < 0 ? ["", value] : [value.slice(0, at), value.slice(at + 1)];
};

export const PARTS: Record<string, Key> = { identity: "tbByValue", year: "tbYear", month: "tbMonth", day: "tbDay", hour: "tbHour" };
export function partOf(text: unknown): [string, string] {
  const found = String(text).match(/^(year|month|day|hour)\((.*)\)$/);
  return found ? [found[2], found[1]] : [String(text), "identity"];
}
export const partText = (column: string, part: string) => (!column ? "" : part === "identity" ? column : part + "(" + column + ")");
export const sortOf = (text: unknown): [string, string] => {
  const found = String(text).match(/^(.*?)(?:\s+(asc|desc))?$/i)!;
  return [found[1], (found[2] || "asc").toLowerCase()];
};
export function partitionLabel(text: string) {
  const [column, part] = partOf(text);
  return part === "identity" ? column : t(PARTS[part]) + " " + column;
}
export function sortLabel(text: string) {
  const [column, order] = sortOf(text);
  return column + (order === "desc" ? " · " + t("tbDesc") : "");
}

export const goneLimit = (value: unknown) => value === true || (/^\d+(\.\d+)?%$/.test(value as string) && parseFloat(value as string) <= 100);

/** A step's table settings with one of them set; an empty one is taken out. */
export function withOption(n: TableStep, field: string, value: unknown, w: Words): Options | undefined {
  const next = w.nameMap(Object.entries(n.table_options || {}));
  const empty = value === undefined || (Array.isArray(value) && (!value.length || (value.length === 1 && !value[0])));
  if (empty) delete next[field];
  else next[field] = value;
  return Object.keys(next).length ? (next as Options) : undefined;
}

/** The column which a run's error names, matched against the translated messages. */
export function conversionColumn(message: unknown) {
  // These are raised sentences: the server sends them with the labels, en.json keeps them apart.
  const keys = ["cannotConvert", "cannotConvertType", "requiredNull", "tableTypeDiffers"] as string[] as Key[];
  const text = String(message || "").replace(/^[\w.]+: /, "");
  for (const key of keys) {
    const pattern = new RegExp(
      t(key)
        .split(/(\{\w+\})/)
        .map((part) => (part === "{column}" ? "(.+?)" : /^\{\w+\}$/.test(part) ? "[^]+?" : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))
        .join(""),
    );
    const found = text.match(pattern);
    if (found) return found[1];
  }
}

// ---- finder ----------------------------------------------------------------
export type Catalog = {
  catalog?: string; capped?: boolean;
  schemas?: { name: string; selectable?: boolean; tables?: number | null }[];
  tables?: { schema: string; name: string; selectable?: boolean }[];
};
export type Item = { name: string; label: string; off?: boolean; typed?: boolean };

export function finderItems(data: Catalog | null, typed: string, schema: string): { items: Item[]; more: number } {
  const query = typed.trim();
  const all = data?.tables || [];
  if (!query)
    return {
      more: 0,
      items: all.filter((x) => x.schema === schema).map((x) => ({ name: x.schema + "." + x.name, label: x.name, off: x.selectable === false })),
    };
  const q = query.toLowerCase();
  const found = all.filter((x) => (x.schema + "." + x.name).toLowerCase().includes(q));
  found.sort((a, b) => Number(b.schema + "." + b.name === query) - Number(a.schema + "." + a.name === query));
  const items: Item[] = found
    .slice(0, 200)
    .map((x) => ({ name: x.schema + "." + x.name, label: x.schema + "." + x.name, off: x.selectable === false }));
  const [first, short] = splitName(query);
  if (first && short && !all.some((x) => x.schema + "." + x.name === query))
    items.push({ name: query, label: t(data && !data.capped ? "tbUseNew" : "tbUseName", { name: query }), typed: true });
  return { items, more: Math.max(0, found.length - 200) };
}

/** Which schema is shown: the one asked for, else the first which has tables. */
export function shownSchema(data: Catalog | null, wanted: string) {
  const schemas = data?.schemas || [];
  if (!data || schemas.some((s) => s.name === wanted)) return wanted;
  return (schemas.find((s) => s.selectable !== false && s.tables) || schemas.find((s) => s.selectable !== false) || schemas[0])?.name || "";
}

// ---- columns dialog --------------------------------------------------------
export function typeState(type: string) {
  const found = type.match(/^decimal\((\d+),(\d+)\)$/);
  return found ? { kind: "decimal", p: found[1], s: found[2] } : { kind: type, p: "18", s: "2" };
}
export type Row = Mapped & { kind: string; p: string; s: string; required: boolean; dirty?: boolean; initial?: string; applied?: string };
export const typeOf = (row: { kind: string; p: string; s: string }) => (row.kind === "decimal" ? `decimal(${row.p},${row.s})` : row.kind);
const rowState = (row: Row) => JSON.stringify([row.include, row.name, typeOf(row), row.required, row.source]);

/** `hasTable`: the table is there, so names and types are its own. */
export function buildRows(n: TableStep, incoming: Incoming[], hasTable: boolean, w: Words) {
  const keys = keyNames(n, w);
  const rows: Row[] = mappedColumns(n, incoming).map((r) => ({
    ...r, ...typeState(r.type), required: r.required ?? (!hasTable && keys.includes(r.name)),
  }));
  const stale = (n.skip || []).filter((s) => !incoming.some((c) => c.name === s));
  if (n.pendingColumns)
    for (const saved of n.pendingColumns) {
      const row = rows.find((r) => r.source === saved.source);
      if (row) Object.assign(row, saved, { dirty: true });
    }
  for (const row of rows) {
    row.initial = row.dirty ? "" : rowState(row);
    row.applied = row.name;
  }
  return { rows, stale };
}

export function rowProblem(rows: Row[], w: Words): [number, "name" | "p", string] | null {
  const seen = new Map<string, number>();
  for (const [i, row] of rows.entries()) {
    if (!row.include) continue;
    if (!row.name.trim()) return [i, "name", t("tbEmptyName")];
    const lower = row.name.toLowerCase();
    if (seen.has(lower)) return [i, "name", t("tbDuplicate", { name: row.name })];
    seen.set(lower, i);
    if (row.kind === "decimal" && !(/^\d+$/.test(row.p) && /^\d+$/.test(row.s) && +row.p >= 1 && +row.p <= 38 && +row.s <= +row.p))
      return [i, "p", t("tbBadDecimal")];
  }
  return null;
}

export function renameReferences(n: TableStep, renames: Map<string, string>, w: Words) {
  const to = (name: string) => renames.get(name) ?? name;
  if (n.c[2][1]) {
    const keys = w.columnsFrom(n.c[2][1]) as string[];
    if (keys.some((k) => renames.has(k))) n.c[2][1] = w.columnText(keys.map(to));
  }
  if (n.c[3][1]) n.c[3][1] = to(n.c[3][1]);
  if (n.dateColumn) n.dateColumn = to(n.dateColumn);
  if (n.table_options) {
    const options = w.nameMap(Object.entries(n.table_options)) as Options;
    if (options.partition)
      options.partition = options.partition.map((x) => {
        const [c, p] = partOf(x);
        return partText(to(c), p);
      });
    if (options.sort)
      options.sort = options.sort.map((x) => {
        if (!x) return x;
        const [c, o] = sortOf(x);
        return to(c) + (o === "desc" ? " desc" : "");
      });
    n.table_options = options;
  }
}

/** Writes only what differs from the incoming columns; untouched entries stay as written. */
export function applyColumns(n: TableStep, rows: Row[], stale: string[], hasTable: boolean, w: Words, confirmed = false) {
  if (rowProblem(rows, w)) {
    n.pendingColumns = rows.map((r) => ({ source: r.source, name: r.name, include: r.include, kind: r.kind, p: r.p, s: r.s, required: r.required }));
    return;
  }
  delete n.pendingColumns;
  const renames = new Map(rows.filter((r) => r.include && r.applied !== r.name).map((r) => [r.applied!, r.name]));
  if (renames.size && !hasTable) renameReferences(n, renames, w);
  const keys = keyNames(n, w), next = new Map<string, Entry>();
  for (const row of rows) {
    row.applied = row.name;
    if (!row.include) continue;
    const key = !hasTable && keys.includes(row.name);
    if (rowState(row) === row.initial && !(confirmed && key && row.required && !row.entry?.required)) {
      if (row.entry !== undefined) next.set(row.name, row.entry);
      continue;
    }
    const entry = w.nameMap(Object.entries(row.entry || {})) as Entry;
    delete entry.from;
    delete entry.type;
    delete entry.required;
    if (row.source !== row.name) entry.from = row.source;
    const type = typeOf(row);
    // A written type stays, also where the rows of today already arrive as it.
    if (type && (row.missing || type !== row.incoming || tbType(row.entry?.type) === type)) entry.type = type;
    if (!hasTable) {
      // A key is ticked by default, so an untick has to be written down.
      if (row.required) entry.required = true;
      else if (key) entry.required = false;
    } else if (row.entry?.required !== undefined) entry.required = row.entry.required;
    if (Object.keys(entry).length) next.set(row.name, entry);
  }
  const order = Object.keys(n.columns || {});
  const names = [...order.filter((k) => next.has(k)), ...[...next.keys()].filter((k) => !order.includes(k))];
  n.columns = names.length ? w.nameMap(names.map((k) => [k, next.get(k)!])) : undefined;
  const skip = new Set([...rows.filter((r) => !r.include).map((r) => r.source), ...stale]);
  const kept = [...(n.skip || []).filter((s) => skip.has(s)), ...[...skip].filter((s) => !(n.skip || []).includes(s))];
  n.skip = kept.length ? kept : undefined;
}

/** The choice of an incoming column for one table column. Returns the rows to go on with. */
export function chooseSource(rows: Row[], column: string, source: string): Row[] {
  for (const r of rows)
    if (r.name === column && !r.missing) {
      // The column this row used before goes back to its own name.
      r.name = r.source;
      Object.assign(r, typeState(r.incoming));
      if (r.name === column) r.include = false;
    }
  // Entries for a column that no longer arrives give way to the choice.
  const left = rows.filter((r) => !(r.missing && r.name === column));
  const next = left.find((r) => r.source === source);
  if (next) {
    next.name = column;
    next.include = true;
  }
  return left;
}

/** Which cells of a row differ from what arrives, and the line which counts them. */
export function changedCells(row: Row, keys: string[], hasTable: boolean) {
  return {
    name: row.include && row.name !== row.source,
    kind: row.include && typeOf(row) !== row.incoming && !row.missing,
    required: row.include && !hasTable && row.required !== keys.includes(row.name),
  };
}

/** What stands under the dialog: the first fault, else columns still used and gone. */
export function columnsMessage(n: TableStep, rows: Row[], hasTable: boolean, w: Words) {
  const problem = rowProblem(rows, w);
  if (problem) return problem[2];
  if (hasTable) return "";
  const names = new Set(rows.filter((r) => r.include).map((r) => r.name));
  const used = [
    ...keyNames(n, w),
    ...(n.table_options?.partition || []).map((x) => partOf(x)[0]),
    ...(n.table_options?.sort || []).map((x) => sortOf(x)[0]),
  ];
  const gone = [...new Set(used.filter((c) => c && !names.has(c)))];
  return gone.length ? t("tbUsedGone", { columns: gone.join(", ") }) : "";
}
