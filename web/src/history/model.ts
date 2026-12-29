// What the history screens work out from the server's answers. No page.
import { arrange, positionRows, reach } from "../core/graph.ts";
import { fill, t } from "../core/i18n.ts";
import { kindText, schema } from "../core/kinds.ts";
import { lengthText } from "../core/incremental.ts";
import { openGraph } from "../core/model.ts";
import type { Edge, Kind, Steps } from "../core/types.ts";
import { toView } from "../canvas/layout.ts";
import type { Changed, Difference, Item, Named, Setting } from "./types.ts";

export const LIMIT_STEP = 100;
/** The server never lists more at once (job_history.listing). */
export const PAGE = 500;

/** A step's own name where the job gave it none: the key, or the table. */
export const stepLabel = (step: Named) => step.name ?? step.id.replace(/^serve\./, "");

export function headline(item: Item): string {
  if (item.title) return item.title;
  if (item.first) return t("histFirst");
  if (item.kind === "restore") return t("histKindRestore");
  if (item.kind === "merge") return t("histKindMerge");
  if (item.changed.length && (item.added.length || item.removed.length)) return t("histBoth");
  const names = [...new Set([...item.changed, ...item.added, ...item.removed].map(stepLabel))];
  if (names.length > 2) return fill(t("histAndMore"), { names: names.slice(0, 2).join(", "), count: names.length - 2 });
  if (names.length) return names.join(", ");
  if (item.job_settings.length) return t("histJobSettings");
  return item.counts.lines_added || item.counts.lines_removed ? t("histOtherChange") : t("histNoChange");
}

/** The names of the people who made these records, where they are more than one. */
export const manyAuthors = (items: Item[]) => new Set(items.map((item) => item.author)).size > 1;

/** What a record shows in the list: the sign of a step, and for one change what was before and after. */
export function entry(item: Item, names: Record<string, string> = {}): { kind: Kind | null; title: string; lines: [string, string] | null } {
  const step = item.changed[0] ?? item.added[0] ?? item.removed[0];
  const kind = (step && kindOf(step.type)) || null;
  const plain = { kind: item.first ? null : kind, title: headline(item), lines: null };
  if (item.title || item.first || item.kind === "restore" || item.kind === "merge") return plain;
  if (item.added.length + item.removed.length + item.changed.length !== 1 || item.job_settings.length) return plain;
  const one = { kind, title: stepLabel(step) };
  const added = () => fill(t("histStepAdded"), { kind: kind ? kindText(kind)[1] : step.type });
  if (item.added.length) return { ...one, lines: [t("histNoStep"), added()] };
  if (item.removed.length) return { ...one, lines: [kind ? kindText(kind)[1] : step.type, t("histGone")] };
  const setting = onlySetting(item.changed[0]);
  if (!setting) return { ...one, lines: null };
  const said = (value: unknown) => settingWords(step.type, setting.setting, value, names);
  return { ...one, lines: apart(said(setting.before), said(setting.after)) };
}

/** Two long values which begin alike are cut to where they differ. */
export function apart(before: string, after: string): [string, string] {
  let same = 0;
  while (same < before.length && before[same] === after[same]) same++;
  if (same <= 16) return [before, after];
  // From the start of a word, with a little of what both say.
  const word = before.lastIndexOf(" ", same - 8);
  const from = word > same - 20 ? word + 1 : same - 8;
  return ["…" + before.slice(from), "…" + after.slice(from)];
}

/** Said beside a headline where it does not say it itself. */
export const origin = (item: Item) => (item.kind === "outside" ? t("histKindOutside") : "");

const day = (at: Date) => `${at.getFullYear()}-${at.getMonth()}-${at.getDate()}`;

export function dayTitle(at: string, lang: string, now = new Date()) {
  const when = new Date(at);
  if (day(when) === day(now)) return t("histToday");
  return new Intl.DateTimeFormat(lang, {
    month: "long", day: "numeric", ...(when.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  }).format(when);
}
export const clock = (at: string, lang: string) =>
  new Intl.DateTimeFormat(lang, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(at));
export const moment = (at: string, lang: string) =>
  new Intl.DateTimeFormat(lang, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(at));

export function byDay(items: Item[], lang: string, now = new Date()) {
  const groups: { title: string; items: Item[] }[] = [];
  for (const item of items) {
    const title = dayTitle(item.at, lang, now);
    if (groups.at(-1)?.title !== title) groups.push({ title, items: [] });
    groups.at(-1)!.items.push(item);
  }
  return groups;
}

export const kindOf = (type: string) => (Object.keys(schema) as Kind[]).find((kind) => schema[kind][0] === type);

/** The settings which no field of a step's own is labelled with, and those of the whole job. */
const extraLabels: Record<string, () => string> = {
  incremental: () => t("chgSwitch"), overlap: () => t("histOverlap"), new_columns: () => t("ncTitle"), date_column: () => t("rdDateColumn"),
  retry: () => t("histRetryRule"), settings: () => t("pyValues"), time_limit: () => t("histTimeLimit"), run_date: () => t("rdName"), after: () => t("histAfterJobs"), notify: () => t("histNotify"),
};

/** A value of one of those, where its words differ from what the file says. */
function extraWords(setting: string, value: unknown): string | null {
  const none = value === null || value === undefined;
  if (setting === "incremental") return none ? t("histNo") : String(value);
  if (setting === "new_columns") return value === "add" ? t("ncAdd") : t("ncStop");
  if (setting === "overlap") {
    if (none) return t("rdDefaultLabel");
    // As the job file may write it: 0, or a number with s, m, h or d.
    const found = /^(\d+) ?([smhd])?$/.exec(String(value));
    return found ? lengthText(Number(found[1]) * ({ s: 1, m: 60, h: 3600, d: 86400 }[found[2] ?? "s"] ?? 1)) : String(value);
  }
  if (setting === "retry") {
    if (none) return t("histNo");
    const rule = value as { times: number; wait: number };
    return fill(t("histRetryValue"), { times: rule.times, wait: lengthText(rule.wait) });
  }
  if (setting === "run_date") {
    if (none) return t("histNo");
    const rule = value as { days_ago?: number; timezone?: string };
    const day = !rule.days_ago ? t("rdToday") : rule.days_ago === 1 ? t("rdYesterday") : fill(t("rdDaysAgo"), { n: rule.days_ago });
    return rule.timezone ? day + " · " + rule.timezone : day;
  }
  return null;
}

/** The setting's name as the step's own settings say it. */
export function settingLabel(type: string, setting: string) {
  if (setting === "name") return t("histName");
  if (setting === "inputs") return t("histInputs");
  const kind = kindOf(type);
  return (kind && kindText(kind)[2][schema[kind].indexOf(setting) - 1]?.[0]) || extraLabels[setting]?.() || setting;
}

export function valueText(value: unknown): string {
  if (value === null || value === undefined || value === "") return t("histEmptyValue");
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.length ? value.map(valueText).join(", ") : t("histEmptyValue");
  if (typeof value === "object")
    return Object.entries(value).map(([key, v]) => key + ": " + valueText(v)).join("\n") || t("histEmptyValue");
  return String(value);
}

const loadModes: Record<string, () => string> = {
  overwrite: () => t("tbOverwrite"), upsert: () => t("tbByKey"), append: () => t("tbAppendOnly"),
  create: () => t("tbCreate"), replace_date: () => t("rdReplaceCard"),
};
const joins: Record<string, () => string> = {
  left: () => fill(t("combineLeft"), { left: t("histLeft") }),
  inner: () => t("combineInner"),
  right: () => fill(t("combineRight"), { right: t("histRight") }),
  full: () => t("combineFull"),
};

/** A value in the words of the step's own settings, not as the job file has it. */
export function valueWords(type: string, setting: string, value: unknown): string {
  // A number of the splitting step is called overlap, too, and stays a number.
  if (type !== "split") {
    const words = extraWords(setting, value);
    if (words !== null) return words;
  }
  // The rule of a run date or a retry is an object, which has no text of its own.
  const text = typeof value === "object" ? "" : String(value ?? "").toLowerCase();
  if (type === "join" && setting === "how") return joins[text || "inner"]?.() ?? valueText(value);
  if (type === "load" && setting === "mode") return loadModes[text]?.() ?? valueText(value);
  if (type === "union" && setting === "fill_missing") return value === true ? t("combineFill") : t("combineStop");
  if (type === "file" && setting === "only_new") return value === true ? t("newFiles") : t("allFiles");
  if (typeof value === "string" && value) return value.trim();
  if (value === true) return t("histYes");
  if (value === false) return t("histNo");
  return valueText(value);
}

/** The steps which lead into a step are said by their names, not by their keys. */
export function settingWords(type: string, setting: string, value: unknown, names: Record<string, string> = {}): string {
  return setting === "inputs" && Array.isArray(value) && value.length
    ? value.map((id) => names[id as string] ?? id).join(", ")
    : valueWords(type, setting, value);
}

/** The one setting a step was changed in, where that says all of it. */
export function onlySetting(step: Changed): Setting | null {
  const settings = step.settings.filter((s) => s.setting !== "name");
  if (settings.length !== 1 || step.code.length) return null;
  // Long text is shown line by line, but one line of it still fits.
  const { lines, before, after } = settings[0];
  return !lines || [before, after].every((v) => !String(v ?? "").trim().includes("\n")) ? settings[0] : null;
}

/** One line under a changed step. */
export function changedWords(step: Changed): string {
  const settings: Setting[] = step.settings.filter((s) => s.setting !== "name");
  if (step.code.length) return t("histCodeChanged");
  if (settings.length === 1) return settingLabel(step.type, settings[0].setting);
  if (settings.length) return fill(t("histSettingsCount"), { count: settings.length });
  return t("histRenamed");
}

/** A job file with the marks of a merge which nobody has finished. */
export const unmerged = (difference: Difference) =>
  difference.files.some((file) => file.lines.some((line) => line.op !== "removed" && /^(<{7}|>{7})( |$)/.test(line.text)));

/** The names by which the server tells the steps of two versions apart (job_diff.graph). */
export function stepIds(steps: Record<string, any>) {
  const ids: Record<string, string> = Object.create(null);
  const loads = Object.entries(steps).filter(([, step]) => step.type === "load");
  for (const [key, step] of loads) ids[key] = "serve." + step.table;
  for (const [key, step] of loads)
    for (const input of step.inputs ?? []) if (steps[input]?.type === "check") ids[input] = ids[key] + ".check";
  for (const key of Object.keys(steps)) ids[key] ??= key;
  return ids;
}

export interface Version { steps: Record<string, any>; ids: Record<string, string> }
export type State = "same" | "added" | "removed" | "changed";
export interface Box { id: string; x: number; y: number; type: string; kind: Kind; name: string; state: State; words: string }
export interface Side { boxes: Box[]; lines: { from: string; to: string; state: State }[]; steps: number }
export interface Drawing { before: Side | null; after: Side | null; width: number; height: number; gaps: { id: string; x: number; y: number }[] }

interface Node { kind: Kind; name: string; type: string }

/** About what stands whole under a box; a Korean letter is twice as wide. */
const fits = (words: string) => !words.includes("\n") && [...words].reduce((n, c) => n + (c > "\u2e80" ? 2 : 1), 0) <= 22;

/** Under a changed step: the values of that side, where they fit. */
function sideWords(step: Changed, old: boolean, names: Record<string, string>) {
  const value = (s: Setting) => settingWords(step.type, s.setting, old ? s.before : s.after, names);
  // One value stands there however long it is, cut at the end of the box.
  const only = onlySetting(step);
  if (only) return value(only);
  const settings = step.settings.filter((s) => s.setting !== "name");
  if (!settings.length || step.code.length) return changedWords(step);
  const words = settings.map(value).join(", ");
  return fits(words) ? words : changedWords(step);
}

/** From one column of a drawing to the next: the boxes and room for a line. */
const PITCH = 144;

/**
 * Both versions on one grid: a step which stayed stands at the same place above
 * and below, a new one has a gap above it and a removed one a gap below.
 * null where a version cannot be drawn.
 */
export function drawing(before: Version | null, after: Version | null, difference: Difference | null, otherNames: Record<string, string>): Drawing | null {
  const changed = difference?.changed ?? [];
  const renamed: Record<string, string> = Object.create(null);
  for (const step of changed) renamed[step.before_id] = step.id;
  const added = new Set(difference?.added.map((step) => step.id));
  const removed = new Set(difference?.removed.map((step) => step.id));

  const read = (version: Version, old: boolean) => {
    const graph = openGraph(structuredClone(version.steps), otherNames);
    const id = (key: string) => {
      const own = version.ids[key] ?? key;
      if (!old) return own;
      // A removed step keeps apart from a new one which has taken its name.
      return removed.has(own) ? own + "\u0000" : renamed[own] ?? own;
    };
    const nodes: Record<string, Node> = Object.create(null);
    for (const [key, step] of Object.entries(graph.N))
      nodes[id(key)] = { kind: step.t, name: step.n, type: version.steps[key].type };
    return { nodes, edges: graph.E.map(([a, b]): Edge => [id(a), id(b)]) };
  };

  try {
    const old = before && read(before, true), now = after && read(after, false);
    const N: Steps = Object.create(null), E: Edge[] = [];
    for (const [id, node] of [...Object.entries(now?.nodes ?? {}), ...Object.entries(old?.nodes ?? {})])
      N[id] ??= { t: node.kind, c: [], n: node.name, s: "", x: NaN, y: NaN } as any;
    for (const [a, b] of [...(now?.edges ?? []), ...(old?.edges ?? [])])
      // A line which the other version turns around would make a circle.
      if (!E.some((e) => e[0] === a && e[1] === b) && !reach(E, b, a)) E.push([a, b]);
    if (!Object.keys(N).length) return { before: null, after: null, width: 0, height: 0, gaps: [] };
    arrange({ N, E }, 0);
    positionRows(N);
    const spots = Object.fromEntries(Object.entries(N).map(([id, step]) => [id, toView(step)]));
    // The canvas has room for a button between two columns; here they stand close.
    const columns = [...new Set(Object.values(spots).map((p) => p.x))].sort((a, b) => a - b);
    const top = Math.min(...Object.values(spots).map((p) => p.y));
    for (const p of Object.values(spots)) {
      p.x = columns.indexOf(p.x) * PITCH + 8;
      p.y -= top - 8;
    }

    const side = (version: ReturnType<typeof read>, other: ReturnType<typeof read> | null, old: boolean): Side => {
      const state = (id: string): State =>
        old ? (id.endsWith("\u0000") ? "removed" : changed.some((c) => c.id === id) ? "changed" : "same")
          : added.has(id) ? "added" : changed.some((c) => c.id === id) ? "changed" : "same";
      const names = Object.fromEntries(Object.entries(version.nodes).map(([id, node]) => [id.replace("\u0000", ""), node.name]));
      return {
        boxes: Object.entries(version.nodes).map(([id, node]) => {
          const step = changed.find((c) => c.id === id), found = state(id);
          return {
            id, ...spots[id], type: node.type, kind: node.kind, name: node.name, state: found,
            words: found === "added" ? t(node.type === "load" ? "histNewTable" : "histNewStep") : found === "removed" ? t("histGone") : step ? sideWords(step, old, names) : "",
          };
        }),
        lines: version.edges.map(([from, to]) => ({
          from, to,
          state: state(from) === "added" || state(to) === "added" ? "added"
            : state(from) === "removed" || state(to) === "removed" ? "removed"
            : other && !other.edges.some((e) => e[0] === from && e[1] === to) ? (old ? "removed" : "added")
            : "same",
        })),
        steps: Object.keys(version.nodes).length,
      };
    };
    const points = Object.values(spots);
    const above = old && side(old, now, true), below = now && side(now, old, false);
    return {
      before: above,
      after: below,
      width: Math.max(...points.map((p) => p.x)) + 140,
      // Only as deep as what a box shows: its sign, its name and, where it has them, its words.
      height: Math.max(...[...(above?.boxes ?? []), ...(below?.boxes ?? [])].map((b) => b.y + (b.words ? 76 : 60))),
      gaps: old && now ? Object.keys(now.nodes).filter((id) => !old.nodes[id]).map((id) => ({ id, ...spots[id] })) : [],
    };
  } catch {
    // Such as a kind of step which this editor does not know.
    return null;
  }
}

/** The sentence of a trouble of Git, with what to do next. */
export function troubleWords(code: string, detail: string) {
  const sentences: Record<string, () => string> = {
    noGit: () => t("histNoGit"),
    timeout: () => t("histTroubleTimeout"),
    noWorkTree: () => t("histTroubleNoWorkTree"),
    readOnly: () => t("histTroubleReadOnly"),
    busy: () => t("histTroubleBusy"),
    branchTaken: () => fill(t("histTroubleBranch"), { detail }),
    checkedOut: () => fill(t("histTroubleCheckedOut"), { detail }),
  };
  return (sentences[code] ?? (() => fill(t("histTroubleFailed"), { detail })))();
}

/** Every side of every change which both made. */
export const allChosen = (conflicts: { file: string; entry: string }[], choices: Record<string, Record<string, string>>) =>
  conflicts.every((conflict) => !!choices[conflict.file]?.[conflict.entry]);
