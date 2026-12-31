// What the AI screens decide, apart from the page: tested in model.test.ts.
import type { Draft, Source } from "./types.ts";

export const sameSource = (a: Source, b: Source) =>
  a.kind === b.kind && a.path === b.path && a.table === b.table && a.connection === b.connection;
export const sourceName = (s: Source) => s.kind === "file" ? s.path!.split("/").pop()! : s.table!;
export const addSource = (list: Source[], next: Source) =>
  list.some((s) => sameSource(s, next)) ? list : [...list, next];
export const dropSource = (list: Source[], gone: Source) => list.filter((s) => !sameSource(s, gone));

/** The turns of one thing asked: an answer of an older one is thrown away. */
export function turns() {
  let now = 0;
  return { next: () => ++now, is: (turn: number) => turn === now };
}

/** Choices go one after another, so that an older calculation cannot replace a
 * newer one; of one question only the last press is sent. */
export function choiceQueue(send: (id: string, value: string) => Promise<void>, changed: () => void) {
  const waiting = new Map<string, string>();
  let running = false;
  const done: (() => void)[] = [];
  async function run() {
    running = true;
    for (let next; (next = waiting.entries().next().value); ) {
      waiting.delete(next[0]);
      await send(...next).catch(() => {});
      changed();
    }
    running = false;
    changed();
    done.splice(0).forEach((tell) => tell());
  }
  return {
    add(id: string, value: string) {
      waiting.set(id, value);
      if (!running) void run();
      changed();
    },
    busy: () => running,
    /** Over when what was chosen is calculated. */
    idle: () => running ? new Promise<void>((over) => done.push(over)) : Promise.resolve(),
    /** What was pressed and is not yet answered. */
    pending: (id: string) => waiting.get(id),
    drop: () => waiting.clear(),
  };
}

/** Steps with which a run of the draft would stop or fail on today's data. */
export const stopping = (draft: Draft) =>
  Object.entries(draft.nodes).filter(([, n]) => n.state === "error" || n.state === "check_failed").map(([key]) => key);

/** Nothing is chosen yet for this question: the person has to. `pending` is a
 * choice which is being calculated. */
export const unchosen = (q: { kind?: string; selected?: string | null }, pending?: string) =>
  q.kind !== "text" && !(pending ?? q.selected);
/** The server applies no draft while a filter which it changed is undecided, or
 * a question whose careful default would undo what was asked (`must`). */
export const holdsApply = (q: { id: string; kind?: string; selected?: string | null; must?: boolean }, pending?: string) =>
  (q.must || q.id.startsWith("keep:")) && unchosen(q, pending);

/** The sentence beside Apply says what the server said of the first of them. */
export function stopReason(draft: Draft) {
  const [key] = stopping(draft);
  if (!key) return "";
  return draft.nodes[key].error || draft.targets.find((x) => x.key === key && x.error)?.error || "";
}

/** Whether the numbers of a draft come from the data: some steps may not have
 * been run, and a draft which took too long has none. */
export function calculation(draft: Pick<Draft, "nodes">) {
  const states = Object.values(draft.nodes);
  if (!states.some((n) => n.rows != null)) return "no";
  return states.every((n) => n.state === "ok") ? "all" : "partly";
}

/** The questions of the name, columns and mode of one table stand together: it
 * is one thing which is asked. */
export function byTable<Q extends { id: string }>(questions: Q[]): Q[][] {
  const groups = new Map<string, Q[]>();
  for (const q of questions) {
    const found = /^(?:held:(?:how|table|exists)|table|mode|columns|emptied|left):(.+)$/.exec(q.id);
    const key = found ? "table " + found[1] : q.id;
    groups.set(key, [...(groups.get(key) ?? []), q]);
  }
  return [...groups.values()];
}

export const columnsFirst = <Q extends { id: string }>(questions: Q[]) =>
  [...questions].sort((a, b) => Number(b.id.startsWith("columns:")) - Number(a.id.startsWith("columns:")));

export const numberType = (type: string) => /^(u?int|float|double|decimal|halffloat)/.test(type);

/** A number which names a row: not a measure, and no amount to write. */
export const idColumn = (name: string) => /(^|_)(id|no)$|[a-z]Id$|\uBC88\uD638$/.test(name);

/** The columns a card of a suggestion shows: the first, or all which name its
 * groups, and the first number which measures something. Without one the next
 * column stands there, with no bar. */
export function cardColumns(columns: { name: string; type: string }[], keys: string[] = []) {
  const named = keys.map((key) => columns.findIndex((c) => c.name === key)).filter((i) => i >= 0);
  const groups = named.length > 1 ? named : [0];
  const other = (i: number) => !groups.includes(i);
  const measure = columns.findIndex((c, i) => other(i) && numberType(c.type) && !idColumn(c.name));
  const value = measure >= 0 ? measure : columns.findIndex((_, i) => other(i));
  return { groups, value, bar: measure >= 0 };
}

/** Where a draft keeps a step, the step of the page is kept: it holds what the
 * YAML does not, as rows of a condition which are not finished. */
export function keptSteps<S>(before: Record<string, S>, after: Record<string, S>, draft: Pick<Draft, "changes">) {
  const changed = new Set([...draft.changes.changed, ...draft.changes.added]);
  return Object.fromEntries(Object.entries(after).map(([k, s]) => [k, before[k] && !changed.has(k) ? before[k] : s]));
}

/** The names in a sentence which stand for values that were not kept. */
export const hiddenIn = (text: string): string[] => [...new Set(text.match(/HIDDEN_\d+/g) ?? [])];
