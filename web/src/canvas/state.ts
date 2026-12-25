// What the canvas shows which the store does not hold: the lineage of a column,
// which its panel tells with tellCanvas({ lineage }).
import { redraw, state } from "../core/store.ts";
import type { LineageInfo } from "./lineage.ts";
import { createView } from "./view.ts";

export const outside: { lineage: LineageInfo | null } = { lineage: null };

/** What the old page drew anew for. A column's marks go when it changes. */
export const drawnSignature = () =>
  JSON.stringify([Object.entries(state.N).map(([k, n]) => [k, n.x, n.y]), state.E, state.sel, state.es, state.tab, state.msg, state.busy]);

export function tellCanvas(change: Partial<typeof outside>) {
  Object.assign(outside, change);
  redraw();
}

/** One view of the one canvas, shared by the cards and the icon view. */
export const view = createView();
