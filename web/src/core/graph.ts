// Changes to the graph which need no page. They change the objects they get.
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

/** The tidy layout. */
export function arrange(graph: Graph, B2: number) {
  const { N, E } = graph;
  const L: Record<string, number> = Object.create(null), R: Record<string, string[]> = Object.create(null);
  const o = order(graph);
  o.forEach((k) => (L[k] = Math.max(0, ...E.filter((e) => e[1] == k).map((e) => L[e[0]] + 1))));
  o.forEach((k) => {
    const band = bandOf(N[k].t);
    const l = band == "collect" ? 0 : band == "serve" ? "serve" : Math.max(1, L[k]);
    (R[l] ??= []).push(k);
  });
  for (const l in R) {
    const position = (k: string) =>
      Number.isFinite(N[k].x) ? N[k].x : l == "serve" ? (N[E.find((e) => e[1] === k)?.[0]!]?.x as number) : 0;
    R[l].sort((a, b) => position(a) - position(b));
    const w = R[l].length * 248 - 18, s = Math.max(12, 915 - w / 2);
    R[l].forEach((k, i) => {
      N[k].x = s + i * 248;
      N[k].y = l === "serve" ? B2 + 16 : l == "0" ? 18 : B1 + 16 + (Number(l) - 1) * 120;
    });
  }
}

/** True where saved positions lie on each other. */
export const overlaps = (N: Steps) =>
  Object.values(N).some((n, i, all) =>
    !Number.isFinite(n.x) || !Number.isFinite(n.y) || all.slice(0, i).some((m) => Math.abs(n.x - m.x) < W && Math.abs(n.y - m.y) < H));

/** A free place and the new step for add(). */
export function newStep(graph: Graph, kind: Kind, x: number, y: number, from: string | undefined, B2: number, canvasW: number) {
  const { N, E } = graph;
  const k = freeId(N, stepNames[kind], null), g = bandOf(kind);
  if (from && g === "transform" && bandOf(N[from].t) === g) y = Math.max(y, N[from].y + 120);
  if (g == "collect") y = 18;
  if (g == "serve") y = B2 + 16;
  x = Math.max(6, Math.min(canvasW - W - 6, x));
  const hit = () =>
    Object.values(N).some((n) => (g == "serve" ? bandOf(n.t) == g : Math.abs(n.y - y) < H + 12) && Math.abs(n.x - x) < W + 12);
  let w = 0;
  while (hit() && w++ < 9) x = x + 248 > canvasW - W - 6 ? 12 : x + 248;
  if (hit()) x = Math.max(...Object.values(N).map((n) => n.x)) + 248;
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
  if (kind === "load" && from && Object.keys(N).some((x) => N[x].raw && reach(E, x, from))) step.c[1][1] = "overwrite";
  if (kind == "sql" && from) step.c[0][1] = "SELECT * FROM " + from;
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
