// Changes to the graph which need no page. They change the objects they get.
import { bandOf, H, kindText, stepNames, W } from "./kinds.ts";
import { freeId, order } from "./model.ts";
import { t } from "./i18n.ts";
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

/** Why a line from a to b cannot be, "" where it can, null where nothing is to be said or done. */
export function linkProblem({ N, E }: Graph, a: string, b: string) {
  const inputs = kindText(N[b].t)[3];
  if (a == b || !inputs || (N[b].t != "union" && N[b].t != "join" && E.some((e) => e[0] == a && e[1] == b))) return null;
  if (N[a].t === "chk" && N[b].t !== "load") return t("badLink");
  if (reach(E, b, a)) return t("cycle");
  return "";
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
