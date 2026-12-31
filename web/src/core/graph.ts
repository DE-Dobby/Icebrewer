// Changes to the graph which need no page. They change the objects they get.
import { codeFacts } from "./feed.ts";
import { bandOf, H, kindText, stepNames, W } from "./kinds.ts";
import { freeId, order } from "./model.ts";
import { fill, t } from "./i18n.ts";
import type { Edge, Graph, Kind, Step, Steps } from "./types.ts";

export const B1 = 120;

export const reach = (E: Edge[], a: string, b: string): boolean => a == b || E.some((e) => e[0] == a && reach(E, e[1], b));

/** Keeps collect and serve steps in their rows. Returns where the serve band begins. */
export function positionRows(N: Steps) {
  let m = B1 + 120;
  for (const k in N) if (bandOf(N[k].t) === "transform") m = Math.max(m, N[k].y + H + 16);
  for (const k in N) {
    if (bandOf(N[k].t) === "collect") N[k].y = 18;
    if (bandOf(N[k].t) === "serve") N[k].y = m + 16;
  }
  return m;
}

/**
 * The tidy layout: a column by the longest way from a source, and rows in which
 * a chain stays straight. A step takes the row of its input, several branches
 * stand around it, and a step with several inputs stands between them.
 */
export function arrange(graph: Graph, B2: number) {
  const { N, E } = graph;
  const L: Record<string, number> = Object.create(null), R: Record<number, string[]> = Object.create(null);
  const o = order(graph);
  o.forEach((k) => {
    const band = bandOf(N[k].t);
    L[k] = band == "collect" ? 0 : Math.max(1, ...E.filter((e) => e[1] == k).map((e) => L[e[0]] + 1));
  });
  // The tables end the flow, in one column behind the last transform.
  const end = Math.max(1, ...o.filter((k) => bandOf(N[k].t) !== "serve").map((k) => L[k] + 1));
  o.forEach((k) => {
    if (bandOf(N[k].t) === "serve") L[k] = end;
    (R[L[k]] ??= []).push(k);
  });
  // Sources keep the order they stand in; new ones come in the order the tables use them.
  const used: string[] = [];
  const walk = (k: string) => {
    if (used.includes(k)) return;
    used.push(k);
    inputsOf(E, k).forEach(walk);
  };
  o.filter((k) => bandOf(N[k].t) === "serve").forEach(walk);
  o.forEach(walk);
  const before = (a: string, b: string) =>
    Number.isFinite(N[a].x) && Number.isFinite(N[b].x) ? N[a].x - N[b].x : used.indexOf(a) - used.indexOf(b);

  const row: Record<string, number> = Object.create(null);
  for (let l = 0; l <= end; l++) {
    const wanted = (R[l] ?? []).map((k) => {
      const inputs = inputsOf(E, k);
      if (!inputs.length) return [k, 0] as const;
      if (inputs.length > 1) return [k, Math.floor(inputs.reduce((sum, a) => sum + row[a], 0) / inputs.length)] as const;
      const beside = (R[l] ?? []).filter((j) => inputsOf(E, j).length === 1 && inputsOf(E, j)[0] === inputs[0]);
      return [k, row[inputs[0]] + beside.indexOf(k) - Math.floor((beside.length - 1) / 2)] as const;
    });
    wanted.sort((a, b) => a[1] - b[1] || before(a[0], b[0]));
    if (l === 0) wanted.sort((a, b) => before(a[0], b[0]));
    let free = -Infinity;
    for (const [k, at] of wanted) {
      row[k] = Math.max(at, free, l === 0 ? 0 : -Infinity);
      free = row[k] + 1;
    }
  }
  const top = Math.min(...o.map((k) => row[k])), height = Math.max(...o.map((k) => row[k])) - top + 1;
  const start = Math.max(12, 915 - (height * 248 - 18) / 2);
  for (const k of o) {
    const band = bandOf(N[k].t);
    N[k].x = start + (row[k] - top) * 248;
    N[k].y = band === "serve" ? B2 + 16 : band === "collect" ? 18 : B1 + 16 + (L[k] - 1) * 120;
  }
}

/** True where saved positions lie on each other. */
export const overlaps = (N: Steps) =>
  Object.values(N).some((n, i, all) =>
    !Number.isFinite(n.x) || !Number.isFinite(n.y) || all.slice(0, i).some((m) => Math.abs(n.x - m.x) < W && Math.abs(n.y - m.y) < H));

/** The place for a step let go on the line from a to b. Where the two stand too close
 * for it, b and what follows it move on. */
export function roomOnLine({ N, E }: Graph, a: string, b: string, y: number) {
  const low = Math.max(B1 + 16, N[a].y + H);
  const table = bandOf(N[b].t) === "serve";
  // Tables move by themselves, behind the last transform.
  if (table || N[b].y - H >= low) return Math.max(low, table ? y : Math.min(y, N[b].y - H));
  const to = Math.max(B1 + 16, N[a].y + 120), by = to + 120 - N[b].y;
  for (const k in N)
    if (bandOf(N[k].t) === "transform" && reach(E, b, k)) N[k].y += by;
  return to;
}

/** The x nearest to the wanted one at which a step dropped at y lies on no other. */
function beside(N: Steps, kind: Kind, x: number, y: number) {
  const band = bandOf(kind);
  // Collect and serve have a column each; the tables move to theirs afterwards.
  const near = Object.values(N).filter((n) =>
    band === "transform" ? bandOf(n.t) !== "serve" && Math.abs(n.y - y) < H : bandOf(n.t) === band);
  const free = (at: number) => at >= 6 && near.every((n) => Math.abs(n.x - at) >= W);
  const places = [x, ...near.flatMap((n) => [n.x - W, n.x + W])].filter(free);
  return places.sort((u, v) => Math.abs(u - x) - Math.abs(v - x))[0];
}

/** Whether rows of a collect step come to this step. Its table keeps what was
 * there: code which remembers how far it has read gives only what is new. */
export const collected = ({ N, E }: Graph, to: string) => Object.keys(N).some((x) => N[x].t === "collect" && reach(E, x, to));

/** How a new table takes what comes to it, where replacing all would lose or be
 * refused: collected rows are added, and changed rows are matched by a key. */
export const modeFor = (graph: Graph, to: string) =>
  Object.keys(graph.N).some((x) => graph.N[x].t === "db" && graph.N[x].incremental !== undefined && reach(graph.E, x, to))
    ? "upsert"
    : remembers(graph, to) ? "append" : "overwrite";

/** Whether some collect step above goes on from where it was. Code which takes
 * no position reads everything each time, so its table is replaced. Code which
 * was not read yet counts as going on until it is. */
const remembers = ({ N, E }: Graph, to: string) =>
  Object.keys(N).some((x) => N[x].t === "collect" && reach(E, x, to) && codeFacts.get(String(N[x].c[0][1]).trim())?.position !== false);

/** The file of a new code step: ``code/<job>_<step>.py``, with a number where
 * that name is taken, so that nothing of another job is opened or written over. */
export function codeName(job: string, step: string, taken: string[]) {
  const stem = job.replace(/\.ya?ml$/i, "").replace(/[^\p{L}\p{N}_]+/gu, "_").replace(/^_+|_+$/g, "");
  const base = "code/" + (stem ? stem + "_" : "") + step;
  const used = new Set(taken.map((name) => name.replace(/^\.\//, "").toLowerCase()));
  let name = base + ".py";
  for (let i = 2; used.has(name.toLowerCase()); i++) name = base + "_" + i + ".py";
  return name;
}

/** A free place and the new step for add(). A dropped step stays where it was let go. */
export function newStep(graph: Graph, kind: Kind, x: number, y: number, from: string | undefined, B2: number, canvasW: number, dropped?: boolean, files?: { job: string; taken: string[] }) {
  const { N, E } = graph;
  const k = freeId(N, stepNames[kind], null), g = bandOf(kind);
  if (!dropped && from && g === "transform" && bandOf(N[from].t) === g) y = Math.max(y, N[from].y + 120);
  if (g == "collect") y = 18;
  if (g == "serve") y = B2 + 16;
  if (!dropped) x = Math.max(6, Math.min(canvasW - W - 6, x));
  const hit = () =>
    Object.values(N).some((n) => (g == "serve" ? bandOf(n.t) == g : Math.abs(n.y - y) < H + 12) && Math.abs(n.x - x) < W + 12);
  let w = 0;
  if (dropped) x = beside(N, kind, Math.max(6, x), y);
  else while (hit() && w++ < 9) x = x + 248 > canvasW - W - 6 ? 12 : x + 248;
  if (!dropped && hit()) x = Math.max(...Object.values(N).map((n) => n.x)) + 248;
  const text = kindText(kind);
  const step: Step = {
    t: kind,
    n: kind == "chk" ? t("checksTitle") : text[1],
    defaultTitle: kind == "chk" || kind == "load",
    suggestId: g === "collect",
    s: text[4],
    x,
    y,
    c: text[2].map((f) => [...f] as [string, string]),
    rules: [],
    unreadable: kind === "file" ? "skip" : undefined,
  };
  // A table which a new step names is one to be made, until the person says otherwise.
  if (kind === "load") step.tableKind = "new";
  if (kind === "load" && from && Object.keys(N).some((x) => N[x].raw && reach(E, x, from))) step.c[1][1] = "overwrite";
  else if (kind === "load" && from) step.c[1][1] = step.fitted = modeFor({ N: { ...N, [k]: step }, E: [...E, [from, k]] }, k);
  if (kind == "sql" && from) step.c[0][1] = "SELECT * FROM " + from;
  // A file of its own, in a folder which holds code only.
  if (kind == "py" || kind == "collect")
    step.c[0][1] = codeName(files?.job ?? "", k, [...(files?.taken ?? []), ...Object.values(N).map((n) => n.c?.[0]?.[1] ?? "")]);
  if (kind == "collect") {
    step.suggestId = false;
    step.defaultTitle = true;
    step.tables = [];
    step.conns = [];
  }
  return { k, step };
}

/** Why a line from a to b cannot be, "" where it can. */
export function linkProblem({ N, E }: Graph, a: string, b: string) {
  const type = N[b].t, inputs = inputsOf(E, b), named = (key: string, k: string) => fill(t(key as never), { name: N[k].n });
  if (!kindText(type)[3]) return named("linkSource", b);
  if (a == b) return t("linkSelf");
  // A join may take one step on both of its sides.
  if (inputs.includes(a) && type !== "join") return type === "union" ? named("linkTwice", a) : t("linkAlready");
  if (N[a].t === "chk" && type !== "load") return t("badLink");
  if (reach(E, b, a)) return t("cycle");
  if (type === "join" && inputs.length > 1) return fill(t("linkFull"), { left: N[inputs[0]].n, right: N[inputs[1]].n });
  if (N[a].t === "chk" && E.some((e) => e[0] == a)) return named("linkCheck", E.find((e) => e[0] == a)![1]);
  return "";
}

export const inputsOf = (E: Edge[], key: string) => E.filter((e) => e[1] == key).map((e) => e[0]);

/** The check in front of a table, which a new line to the table goes into. */
export function checkBefore({ N, E }: Graph, a: string, b: string) {
  const input = inputsOf(E, b)[0];
  return N[b].t === "load" && N[a].t !== "chk" && input !== undefined && N[input].t === "chk" ? input : undefined;
}

/** The tables of a collect step with several, of which a line takes one. */
export const outputsOf = (n: { t: string; tables?: string[] } | undefined): string[] => (n?.t === "collect" && (n.tables?.length ?? 0) > 1 ? n.tables! : []);

/** A line, with the table it takes where that is said. */
export const edge = (from: string, to: string, output?: string): Edge => (output ? [from, to, output] : [from, to]);

/** A new line takes the only table which nothing reads yet. Else the person chooses. */
export function takeOutput({ N, E }: Graph, from: string, to: string) {
  const at = E.findIndex((e) => e[0] === from && e[1] === to && !e[2]);
  const free = outputsOf(N[from]).filter((table) => !E.some((e) => e[0] === from && e[2] === table));
  if (at >= 0 && free.length === 1) E[at] = [from, to, free[0]];
}

/** Notes what a line at this place of a join leaves empty. Call before it is taken away. */
export function vacate({ N, E }: Graph, index: number) {
  const [from, b] = E[index], n = N[b];
  if (n?.t !== "join") return;
  const before = E.slice(0, index).filter((e) => e[1] === b).length, count = inputsOf(E, b).length;
  // Which sides the lines which are there stand on.
  const sides = n.vacant ? [0, 1].filter((i) => n.vacant![i] === null) : count === 2 ? [0, 1] : [];
  if (sides.length !== count || !count) return;
  const vacant: [string | null, string | null] = n.vacant ? [...n.vacant] : [null, null];
  vacant[sides[before]] = from;
  n.vacant = vacant;
}

/** Adds a line. In a join it takes the side which it, or else another line, left empty. */
export function connect({ N, E }: Graph, a: string, b: string) {
  const vacant = N[b].vacant;
  if (!vacant) return void E.push([a, b]);
  const side = vacant[0] === a || (vacant[1] !== a && vacant[0] !== null) ? 0 : 1;
  vacant[side] = null;
  const first = E.findIndex((e) => e[1] === b);
  if (side === 0 && first >= 0) E.splice(first, 0, [a, b]);
  else E.push([a, b]);
  N[b].vacant = vacant[0] === null && vacant[1] === null ? undefined : [...vacant];
}

/** What a line leads to, as the user knows it: a check stands for its table. */
export function leadsTo({ N, E }: Graph, b: string) {
  const table = N[b].t === "chk" ? E.find((e) => e[0] === b)?.[1] : undefined;
  return N[table ?? b].n;
}

/** The transforms whose rows no table takes. Nothing is said of a job without tables. */
export function unwired({ N, E }: Graph) {
  const keys = Object.keys(N);
  if (!keys.some((k) => N[k].t === "load")) return [];
  const used = new Set(keys.filter((k) => ["load", "chk"].includes(N[k].t) || N[k].insert || N[k].placing === "?"));
  for (let size = -1; size !== used.size; ) {
    size = used.size;
    for (const [a, b] of E) if (used.has(b)) used.add(a);
  }
  return keys.filter((k) => bandOf(N[k].t) === "transform" && !used.has(k));
}

export interface Place { end: string; a: string; b: string }
/** Where the chain which ends in this unused step can go: on a line which leaves the step it hangs on. */
export function placesFor(graph: Graph, end: string): Place[] {
  const { N, E } = graph, loose = new Set(unwired(graph)), chain = Object.keys(N).filter((k) => loose.has(k) && reach(E, k, end));
  const roots = [...new Set(E.filter(([a, b]) => chain.includes(b) && !loose.has(a)).map(([a]) => a))];
  return roots.flatMap((a) => E.filter(([from, b]) => from === a && !loose.has(b) && N[a].t !== "chk").map(([, b]) => ({ end, a, b })));
}

/** The tables which would take a whole saved table again on every run: an
 * appending load after a file step which saves the raw rows of new files only. */
export function rawAppends(N: Steps, E: Edge[]) {
  const tracked = Object.keys(N).filter((k) => N[k].t === "file" && N[k].raw != null && N[k].c[1][1] === "true");
  if (!tracked.length) return [];
  return Object.keys(N)
    .filter((k) => N[k].t === "load" && N[k].c[1][1] === "append" && tracked.some((a) => reach(E, a, k)))
    .map((k) => N[k].c[0][1] || N[k].n);
}
