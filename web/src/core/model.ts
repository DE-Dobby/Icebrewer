// The job as the server and drafts know it, from the graph and back. A port of
// serialize and openGraph of the old editor: both must write the same bytes.
import { nameMap, parseData } from "./values.ts";
import { kindText, schema, stepNames } from "./kinds.ts";
import { t } from "./i18n.ts";
import type { Edge, Graph, Kind, Step, Steps } from "./types.ts";
import { edge } from "./graph.ts";

export const csvPath = (path: string) => /\.(?:csv|tsv)(?:\.(?:gz|zst|bz2|xz))?$/i.test(path);
export const docPath = (path: string) => /(\.(md|markdown|txt|pdf|docx|pptx)|\.\{[a-z0-9,]+\}|\*)$/i.test(path || "");
/** The settings which are whole numbers, with the smallest allowed. */
export const integerFields: Record<string, number> = { min_rows: 0, row_limit: 1, split: 1, overlap: 0 };

export const pairRows = (n: Step): [string, string][] => n.pairs || [[n.c[1][1], n.c[1][1]]];
export function validPairs(n: Step) {
  const rows = pairRows(n);
  return [0, 1].every((side) => rows.every((pair) => pair[side].trim()) && new Set(rows.map((pair) => pair[side])).size === rows.length);
}

// Text which reads back as itself without quotes.
export function plainText(value: string) {
  if (!value || /[,"\r\n]|^\s|\s$|^-?\.(nan|inf)$/.test(value)) return false;
  try { JSON.parse(value); return false; } catch { return true; }
}
// Split only between literals. Escaped quotes and backslashes inside JSON
// strings don't start or end a field.
export function tokens(text: string) {
  let start = 0, quoted = false;
  const values: string[] = [];
  for (let i = 0; i < text.length; i++) {
    if (quoted && text[i] === "\\") i++;
    else if (text[i] === '"') quoted = !quoted;
    else if (!quoted && text[i] === ",") {
      values.push(text.slice(start, i).trim());
      start = i + 1;
    }
  }
  return [...values, text.slice(start).trim()];
}
export function columnText(names: any): string {
  return [].concat(names).map((name: any) => name?.invalidQuote ?? (/[,"\r\n]|^\s|\s$/.test(name) ? JSON.stringify(name) : name)).join(", ");
}
function quotedValue(token: string): any {
  // Preserve unfinished input separately from a valid quoted string.
  try {
    const value = JSON.parse(token);
    if (typeof value === "string") return value;
  } catch {}
  return { invalidQuote: token };
}
export const columnsFrom = (text: string): any[] => tokens(text).map((token) => (token.includes('"') ? quotedValue(token) : token));
export function literal(v: string): any {
  if (v.includes('"')) return quotedValue(v);
  if (!v) return null;
  if (/^-?\.(nan|inf)$/.test(v)) return { number: v };
  try {
    const value = JSON.parse(v);
    if (typeof value === "number" && (!Number.isSafeInteger(value) || /[.eE]/.test(v))) return { number: v };
    return value;
  } catch {
    return v;
  }
}

export function readRules(s: any) {
  const rows: any[][] = s.pendingRules ?? ["not_null", "values", "range", "exists_in"].flatMap((kind) =>
    kind === "not_null" ? (s[kind] ? [[kind, s[kind]]] : [])
      : Object.entries(s[kind] || {}).map(([col, v]) => [kind, col, v]));
  return rows.map(([kind, col, v]) => ({
    kind,
    col: kind === "not_null" ? columnText(col) : col,
    arg: Array.isArray(v)
      // Quoted only where the text would be read as something else.
      ? v.map((x: any) => x?.number ?? x?.invalidQuote
          ?? (typeof x === "string" && plainText(x) ? x : JSON.stringify(x))).join(", ")
      : v ?? "",
  }));
}
export function duplicateRule(n: Step) {
  const seen = new Set();
  return n.rules?.findIndex(({ kind, col }) => {
    if (kind === "not_null" || !col.trim()) return false;
    const key = kind + ":" + col;
    if (seen.has(key)) return true;
    seen.add(key);
    return false;
  }) ?? -1;
}
function writeRules(s: any, n: Step) {
  // Decode every row before deciding whether a map can represent it.
  // A draft keeps ordered typed rows for duplicate or unfinished rules.
  const rows: any[][] = (n.rules || []).map(({ kind, col, arg }) =>
    kind === "not_null" ? [kind, columnsFrom(col)] :
    [kind, col, kind === "exists_in" ? arg : arg.trim() ? tokens(arg).map(literal) : []]);
  if (duplicateRule(n) >= 0 || rows.some(([kind, col, v]) =>
    kind === "not_null" ? col.some((x: any) => !x || x.invalidQuote) :
    !col.trim() || !v.length || (Array.isArray(v) && v.some((x) => x?.invalidQuote)))) {
    s.pendingRules = rows;
  } else {
    for (const [kind, col, v] of rows) {
      if (kind === "not_null") (s.not_null ??= []).push(...col);
      else (s[kind] ??= Object.create(null))[col] = v;
    }
  }
}

// ---- the job's table settings ----
function readTableSettings(s: any) {
  const copy = (value: unknown) => (value === undefined ? undefined : parseData<any>(JSON.stringify(value)));
  return { columns: copy(s.columns), skip: copy(s.skip), table_options: copy(s.table_options),
    pendingColumns: copy(s.pendingColumns), byGroup: s.pendingGroup ?? !!s.replace_by, newColumns: s.new_columns };
}
function writeTableSettings(s: any, n: Step, draft: boolean) {
  if (n.columns !== undefined) s.columns = n.columns;
  if (n.skip !== undefined) s.skip = n.skip;
  if (n.table_options !== undefined) {
    if (draft) s.table_options = n.table_options;
    else {
      // Unfinished partition or sort rows stay in the editor and its drafts.
      const out = nameMap<any>(Object.entries(n.table_options));
      for (const field of ["partition", "sort"]) if (Array.isArray(out[field])) {
        out[field] = out[field].filter(Boolean);
        if (!out[field].length) delete out[field];
      }
      if (Object.keys(out).length) s.table_options = out;
    }
  }
  if (n.pendingColumns) s.pendingColumns = n.pendingColumns;
  if (n.newColumns !== undefined) s.new_columns = n.newColumns;
  // Drafts keep the group column while another load type is selected.
  if (draft && (n.byGroup || n.c[3][1])) s.pendingGroup = !!n.byGroup;
}

// ---- tidy columns ----
// From the saved step. A draft already holds its own rows.
function tidyRead(n: Step, s: any) {
  if (n.build) return;
  const build: { edits: any[]; add: any[] } = (n.build = { edits: [], add: [] });
  for (const [name, v] of Object.entries<any>(s.columns || {})) {
    const entry = v && typeof v === "object" ? v : {};
    if (entry.sql != null) build.add.push({ name, sql: String(entry.sql), type: entry.type || "" });
    else build.edits.push({ from: entry.from ?? name, name, type: entry.type || "", listed: { from: entry.from != null } });
  }
  for (const from of [].concat(s.skip || [])) {
    const edit = build.edits.find((e) => e.from === from);
    if (edit) edit.drop = true;
    else build.edits.push({ from, name: from, type: "", drop: true });
  }
}
export const tidyChanged = (e: any) => !!e && (e.drop || e.name !== e.from || !!e.type);
function tidyWrite(s: any, n: Step) {
  const build = n.build || { edits: [], add: [] }, columns: [string, any][] = [], skip: string[] = [];
  for (const edit of build.edits) {
    if (edit.drop) { skip.push(edit.from); continue; }
    if (!tidyChanged(edit) && !edit.listed) continue;
    const entry: any = {};
    if (edit.name !== edit.from || edit.listed?.from) entry.from = edit.from;
    if (edit.type) entry.type = edit.type;
    columns.push([edit.name, entry]);
  }
  for (const { name, sql, type } of build.add) columns.push([name, type ? { sql, type } : { sql }]);
  s.columns = nameMap(columns);
  if (skip.length) s.skip = skip;
}

/** The nodes of the job file which a card stands for: a collect step has one for each of its tables. */
export const nodesOf = (key: string, n: Step) => (n.t === "collect" && n.tables?.length ? n.tables.map((table) => key + "." + table) : [key]);
/** The card which a node of the job file belongs to. */
export const cardOf = (N: Steps, key: string) => (Object.hasOwn(N, key) || !key.includes(".") ? key : N[key.split(".")[0]]?.t === "collect" ? key.split(".")[0] : key);

/** The node names which the lines into a step stand for. */
function inputNames({ N, E }: Graph, key: string) {
  return E.filter((e) => e[1] == key).map(([from, , output]) => {
    const source = N[from];
    if (source?.t !== "collect" || !source.tables?.length) return from;
    // Where there are several and none is said, the step's own name is kept: no run takes it.
    const table = source.tables.length === 1 ? source.tables[0] : output;
    return table && source.tables.includes(table) ? from + "." + table : from;
  });
}

// Drafts retain inactive fields. Only project the applicable ones into YAML.
export function serialize({ N, E }: Graph, draft = false): Record<string, any> {
  return nameMap(
    Object.entries(N).flatMap(([key, n]) => {
      if (n.t === "collect") return writeCollect(key, n);
      const [type, ...fields] = schema[n.t];
      const s: any = {
        type,
        name: n.defaultTitle ? undefined : n.n,
        x: n.x,
        y: n.y,
        inputs: inputNames({ N, E }, key),
      };
      fields.forEach((f, i) => {
        let v: any = n.c[i][1];
        if (n.t == "load" && i >= 2) {
          if (!draft && (s.mode !== "upsert" || !v.trim() || (i === 3 && !n.byGroup))) return;
        }
        if ((f === "unique" || (n.t === "load" && f === "key")) && v) {
          const names = columnsFrom(v);
          v = names.length === 1 && !n.listKey ? names[0] : names;
        }
        if (f == "fill_missing") {
          s[f] = v == "fill";
          return;
        }
        if ((v === "" && f !== "group_by") || (!draft && n.t == "file" && i >= 2 && !csvPath(s.path))) return;
        if (f == "delimiter" && v == "\\t") v = "\t";
        // The header is a list of names where they were chosen.
        s[f] = Array.isArray(v) ? v : f == "only_new" || f == "header" || f == "cite" ? String(v) == "true"
          : Object.hasOwn(integerFields, f)
            ? /^\d+$/.test(v) ? literal(String(v).replace(/^0+(?=\d)/, "")) : { invalidNumber: v }
            : v;
      });
      if (n.t === "join" && n.pairs) {
        const [[a, b]] = n.pairs;
        if (!validPairs(n)) { s.pendingPairs = n.pairs; s.mappedKey = n.mappedKey; }
        else s.key = n.pairs.length === 1 && a === b && !n.mappedKey ? a : nameMap(n.pairs);
      }
      if (n.t === "join" && n.take) s.take = n.take;
      if (draft && n.vacant) s.vacant = n.vacant;
      // Which part of each document is read.
      if (n.t === "file") { if (n.parts) s.parts = n.parts; else delete s.parts; }
      // Only documents are left out, and neither with only_new nor a raw copy.
      if (n.unreadable && (draft || n.unreadable === "stop" || (docPath(s.path) && !s.only_new && !n.raw)))
        s.unreadable = n.unreadable;
      // Like the key, it goes into YAML only with upsert.
      if (n.removeMissing !== undefined && (draft || s.mode === "upsert")) s.remove_missing = n.removeMissing;
      // Aggregate names that are not text, and dedupe's key list and keep.
      if (n.groupMap) s.group_by = nameMap(n.groupMap);
      if (n.metricMap) s.metrics = nameMap(n.metricMap);
      if (n.t === "dd") {
        const names = columnsFrom(n.c[0][1]);
        if (n.c[0][1]) s.key = names.length === 1 && !n.listKey ? names[0] : names;
        if (n.keep) s.keep = n.keep;
      }
      if (n.types && (draft || csvPath(s.path))) s.types = n.types;
      // Rows being edited, unfinished ones included. Never written to YAML.
      if (n.build && draft) s.build = n.build;
      if (n.read && (draft || n.raw != null || n.t === "ice")) s.read = n.read;
      if (n.raw != null) {
        s.save_raw = n.raw;
        if (n.overwriteRaw != null) s.overwrite_raw = n.overwriteRaw;
      }
      if (n.t === "py") {
        if (n.settings !== undefined) s.settings = n.settings;
        if (n.timeLimit !== undefined) s.time_limit = n.timeLimit;
      }
      if (n.t == "chk") writeRules(s, n);
      if (n.t == "chk" && n.search) s.search = n.search;
      if (n.t == "chk" && n.warnOnly) s.warn_only = true;
      if (n.t == "load") writeTableSettings(s, n, draft);
      if (n.dateColumn && (draft || n.t === "db" || s.mode === "replace_date")) s.date_column = n.dateColumn;
      // What replace_from replaces by, and how far back it may reach.
      if (s.mode === "replace_from") {
        if (n.replaceColumn !== undefined) s.column = n.replaceColumn;
        if (n.maxBack !== undefined) s.max_back = n.maxBack;
      }
      if (n.t === "db" && n.incremental !== undefined) {
        s.incremental = n.incremental;
        if (n.overlap !== undefined) s.overlap = n.overlap;
      }
      if (n.t == "cols") tidyWrite(s, n);
      return [[key, s] as const];
    }),
  );
}

function writeCollect(key: string, n: Step) {
  const given = n.tables?.length ? n.tables : null;
  return nodesOf(key, n).map((node, i) => [node, {
    type: "collect",
    collect: key,
    name: n.defaultTitle ? undefined : n.n,
    x: n.x,
    y: n.y,
    inputs: [] as string[],
    code: n.c[0][1],
    tables: given,
    output: given ? given[i] : null,
    ...(n.conns?.length ? { connections: n.conns } : {}),
    ...(n.settings !== undefined ? { settings: n.settings } : {}),
    ...(n.timeLimit !== undefined ? { time_limit: n.timeLimit } : {}),
  }] as const);
}

/** Keys in an order where every step comes after its inputs. Throws on a cycle. */
export function order({ N, E }: Graph) {
  const o: string[] = [], D = new Set(Object.keys(N));
  while (D.size) {
    const before = D.size;
    for (const k of [...D])
      if (!E.some((e) => e[1] == k && D.has(e[0]))) {
        o.push(k);
        D.delete(k);
      }
    if (before == D.size) throw Error(t("cycle"));
  }
  return o;
}

/** otherNames: the default names in the other language, by kind. */
export function openGraph(steps: Record<string, any>, otherNames: Record<string, string>): Graph {
  const N: Steps = Object.create(null), E: Edge[] = [];
  const cards: Record<string, string> = Object.create(null);
  for (const [k, s] of Object.entries(steps)) if (s.type === "collect") cards[k] = s.collect;
  for (const [k, s] of Object.entries(steps)) {
    if (s.type === "collect") {
      if (Object.hasOwn(N, s.collect)) continue;
      const text = kindText("collect");
      N[s.collect] = {
        t: "collect", c: [[text[2][0][0], s.code ?? ""]], rules: [], x: s.x, y: s.y, s: text[4],
        n: s.name ?? text[1], defaultTitle: s.name == null,
        tables: s.tables ?? [], conns: s.connections ?? [], settings: s.settings, timeLimit: s.time_limit,
      };
      continue;
    }
    const kind = (Object.keys(schema) as Kind[]).find((x) => schema[x][0] == s.type);
    if (!kind) throw Error(t("unknown"));
    const text = kindText(kind);
    const pairs = s.pendingPairs ?? (kind === "join" && s.key && typeof s.key === "object" ? Object.entries(s.key) : undefined);
    const pairsOf = (value: any) => (value && typeof value === "object" ? (Object.entries(value) as [string, any][]) : undefined);
    const groupMap = kind === "agg" ? pairsOf(s.group_by) : undefined, metricMap = kind === "agg" ? pairsOf(s.metrics) : undefined;
    const c = text[2].map(([l, v], i): [string, any] => [
      l,
      pairs && i === 1 ? pairs[0][0] :
      groupMap && i === 0 ? groupMap.map(([name]) => name).join(", ") :
      metricMap && i === 1 ? metricMap.map(([name, expr]) => name + ": " + expr).join("\n") :
      kind == "dd" && s.key ? columnText(s.key) :
      kind == "load" && i == 2 && s.key ? columnText(s.key) :
      kind == "union" ? (s.fill_missing ? "fill" : "strict") :
      (kind == "chk" && i === 0 && s.unique
        ? columnText(s.unique)
        : kind == "file" && i == 1 ? (s.only_new ? "true" : "")
        : kind == "file" && i == 2 && s.delimiter === "\t" ? "\\t"
        : kind == "file" && i == 4 && s.header != null ? (Array.isArray(s.header) ? s.header : String(s.header))
        : s[schema[kind][i + 1]]?.number ?? s[schema[kind][i + 1]]?.invalidNumber ?? s[schema[kind][i + 1]]) ?? (kind == "join" && i == 0 ? v : ""),
    ]);
    N[k] = {
      t: kind,
      c,
      build: s.build, vacant: s.vacant, take: s.take, dateColumn: s.date_column, incremental: s.incremental, overlap: kind === "db" ? s.overlap : undefined,
      groupMap, metricMap, keep: s.keep, replaceColumn: kind === "load" ? s.column : undefined, maxBack: kind === "load" ? s.max_back : undefined, removeMissing: s.remove_missing, parts: s.parts, unreadable: s.unreadable,
      mappedKey: s.pendingPairs ? s.mappedKey : !!pairs, listKey: Array.isArray(s.unique ?? s.key), pairs, types: s.types, read: s.read, raw: s.save_raw, overwriteRaw: s.overwrite_raw,
      n: s.name != null && s.name === otherNames[kind] ? text[1]
        : s.name ?? (kind == "load" ? s.table || text[1] : s.table ?? (kind == "chk" ? t("checksTitle") : k)),
      defaultTitle: (kind == "chk" || kind == "load") && s.name == null,
      rules: kind == "chk" ? readRules(s) : [],
      search: s.search && { ...s.search },
      warnOnly: s.warn_only || undefined,
      x: s.x,
      y: s.y,
      s: text[4],
      ...(kind === "load" ? readTableSettings(s) : {}),
      ...(kind === "py" ? { settings: s.settings, timeLimit: s.time_limit } : {}),
    };
    if (kind === "cols") tidyRead(N[k], s);
    for (const input of s.inputs || []) {
      // A draft keeps a line whose table is not chosen yet under the collect step's name.
      if (!Object.hasOwn(steps, input) && !Object.values(cards).includes(input)) throw Error(t("missing"));
      E.push(edge(cards[input] ?? input, k, steps[input]?.output ?? undefined));
    }
  }
  order({ N, E });
  return { N, E };
}

/** A step ID which no other step has. */
export function freeId(N: Steps, base: string, current: string | null) {
  let key = base, i = 2;
  while (key !== current && Object.hasOwn(N, key)) key = base + "_" + i++;
  return key;
}

/** The file's or table's own name, as the user wrote it. */
export function sourceTitle(n: Step) {
  const value: string = (n.t === "db" ? n.c[1]?.[1] : n.c[0]?.[1]) || "";
  if (n.t !== "file") return n.t === "db" || n.t === "ice" ? value.split(".").pop()! : "";
  const parts = value.split(/[\\/]/);
  const name = parts.pop()!.replace(/\.(gz|zst|bz2|xz)$/i, "").replace(/\.[^.]*$/, "");
  if (name.includes("*") && !name.includes("[*]")) return parts.pop() || "";
  // A path writes a literal [ * or ? in brackets; a title does not.
  return name.replace(/\[([\[\]*?])\]/g, "$1");
}

/** The ID a fresh source would take from its file or table. */
export function suggestedId(n: Step) {
  let name: string = n.c[0][1];
  if (n.t === "file") {
    const parts = name.split(/[\\/]/);
    name = parts.pop()!.replace(/\.(gz|zst|bz2|xz)$/i, "").replace(/\.[^.]*$/, "");
    if (!/[a-z0-9]/i.test(name)) name = parts.pop() || "";
  } else {
    name = (n.t === "db" ? n.c[1][1] || name : name).split(".").pop()!;
  }
  let base = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  if (/^\d/.test(base)) base = stepNames[n.t] + "_" + base;
  return base || stepNames[n.t];
}
