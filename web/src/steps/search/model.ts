import type { Step } from "../../core/types";

type Nodes = Record<string, Step>;

/** The load steps with a table which what this step makes reaches, in the job's order. */
export function tablesFed(N: Nodes, E: [string, string, string?][], from: string): string[] {
  const reaches = (a: string, b: string): boolean => a === b || E.some((e) => e[0] === a && reaches(e[1], b));
  return Object.keys(N).filter((k) => N[k].t === "load" && reaches(from, k) && !!N[k].c[0][1]);
}

/** The model shown as chosen: the step's own, else the table's, else the usual one. Unknown until the tables answered. */
export const checkedModel = (own: string, held: { model?: string } | null) => own || (held ? held.model || "accurate" : "");

/** The table already holds another model's vectors than the one asked for. */
export const changesModel = (own: string, held: string | undefined) => !!held && !!own && own !== held;
