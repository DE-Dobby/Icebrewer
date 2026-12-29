// Where the canvas puts things. No page, no React.
//
// A job keeps its places as it always has (core/graph.ts: sources in a row on
// top, tables in a row below, x along a row and y from row to row). The canvas
// shows them turned a quarter: the flow runs from left to right, so a saved
// layout stays as it was and no file changes. toView and fromView are the only
// two places which know this.
import { B1 } from "../core/graph.ts";

export { B1 } from "../core/graph.ts";
import { H } from "../core/kinds.ts";
export { H, W } from "../core/kinds.ts";

/** The box of a step on the canvas, and where the middle of its shape stands in it. */
export const NW = 132,
  NH = 84,
  CY = 22,
  /** From the middle of the box to where a line starts or ends. */
  EDGE = 24;
// TOP keeps the first row clear of the search and zoom controls over the canvas.
const SX = 1.6, SY = 0.42, LEFT = 24, TOP = 64;

export type Band = "co" | "tr" | "sv";
export interface Point {
  x: number;
  y: number;
}
export interface Spot extends Point {
  band: Band;
}

/** Puts collect and serve steps into their fixed rows. Returns where the serve band starts. */
export function positionRows(spots: Spot[]): number {
  let b2 = B1 + 120;
  for (const s of spots) if (s.band === "tr") b2 = Math.max(b2, s.y + H + 16);
  for (const s of spots) {
    if (s.band === "co") s.y = 18;
    if (s.band === "sv") s.y = b2 + 16;
  }
  return b2;
}

export const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

export const toView = (p: Point): Point => ({ x: (p.y - 18) * SX + LEFT, y: p.x * SY + TOP });
export const fromView = (p: Point): Point => ({ x: (p.y - TOP) / SY, y: (p.x - LEFT) / SX + 18 });

export function canvasSize(spots: Point[]) {
  let width = 1200, height = 700;
  for (const s of spots) {
    width = Math.max(width, s.x + NW + 200);
    height = Math.max(height, s.y + NH + 200);
  }
  return { width, height };
}

export const curve = (x: number, y: number, X: number, Y: number) => {
  const m = Math.max(24, Math.abs(X - x) / 2);
  return `M${x} ${y}C${x + m} ${y} ${X - m} ${Y} ${X} ${Y}`;
};

/** A point of a cubic curve. */
const on = (t: number, a: number, b: number, c: number, d: number) =>
  (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d;

const covers = (n: Point, x: number, y: number, pad = 0) =>
  x >= n.x + NW / 2 - 30 - pad && x <= n.x + NW / 2 + 30 + pad && y >= n.y - pad && y <= n.y + NH + pad;

/**
 * A line's path and where its insert button may sit. A line which would run
 * through another step takes a clear lane above or below it.
 */
export function route(a: Point, b: Point, all: Point[]): [string, Point[]] {
  const x = a.x + NW / 2 + EDGE, y = a.y + CY, X = b.x + NW / 2 - EDGE, Y = b.y + CY;
  const m = Math.max(24, Math.abs(X - x) / 2);
  const at = (t: number) => ({ x: on(t, x, x + m, X - m, X), y: on(t, y, y, Y, Y) });
  const others = all.filter((n) => n !== a && n !== b);
  const samples = Array.from({ length: 33 }, (_, i) => at(i / 32));
  const hit = others.filter((n) => samples.some((p) => covers(n, p.x, p.y)));
  if (hit.length && X - x > 120) {
    const clear = (lane: number) =>
      others.every((n) => n.x + NW < x + 40 || n.x > X - 40 || lane < n.y - 8 || lane > n.y + NH + 2);
    const lane = hit
      .flatMap((n) => [n.y - 12, n.y + NH + 8])
      .filter((v) => v >= 0)
      .sort((u, v) => Math.abs(u - y) + Math.abs(u - Y) - (Math.abs(v - y) + Math.abs(v - Y)))
      .find(clear);
    if (lane != null) {
      const d = `M${x} ${y}C${x + 40} ${y} ${x + 24} ${lane} ${x + 64} ${lane}H${X - 64}C${X - 24} ${lane} ${X - 40} ${Y} ${X} ${Y}`;
      const middle = (x + X) / 2;
      return [d, [{ x: middle, y: lane }, { x: x + 80, y: lane }, { x: X - 80, y: lane }]];
    }
  }
  return [curve(x, y, X, Y), [0.5, 0.38, 0.62, 0.26, 0.74].map(at)];
}

/** Where a line's buttons stand: on the line, clear of the steps. */
export function toolSpot([, points]: [string, Point[]], all: Point[]) {
  // The two buttons stand side by side, 23 apart.
  const clear = (p: Point) => all.every((n) => !covers(n, p.x - 11, p.y, 9) && !covers(n, p.x + 12, p.y, 9));
  const spot = points.find(clear) ?? points[0];
  return { x: spot.x, y: spot.y };
}

/** The step whose input dot is within reach of the pointer. */
export function nearInput<T extends Point>(at: Point, spots: T[], reach: number): T | undefined {
  const far = (s: T) => Math.hypot(at.x - (s.x + NW / 2 - EDGE), at.y - (s.y + CY));
  return spots.filter((s) => far(s) <= reach).sort((s, u) => far(s) - far(u))[0];
}

/** Line width by the row count shown on the card. */
export function lineWidth(rows: string | undefined): number {
  const n = +String(rows || "").replace(/\D/g, "");
  return n ? clamp(1 + Math.log10(n) * 0.35, 1.3, 3) : 1.8;
}

/** Room which the controls over the canvas take: the search and zoom above, the step bar below. */
export const FREE = { side: 32, top: 64, bottom: 100 };

/** The bounds of the graph and the zoom at which all of it would fit. */
export function fitBox(spots: Point[], width: number, height: number) {
  if (!spots.length || !width) return;
  let x = Infinity, y = Infinity, X = -Infinity, Y = -Infinity;
  for (const s of spots) {
    x = Math.min(x, s.x);
    y = Math.min(y, s.y);
    X = Math.max(X, s.x + NW);
    Y = Math.max(Y, s.y + NH);
  }
  const scale = Math.min((width - 2 * FREE.side) / (X - x), Math.max(80, height - FREE.top - FREE.bottom) / (Y - y));
  return { x, y, X, Y, scale };
}

export const MIN_ZOOM = 0.3,
  MAX_ZOOM = 2.8;

/** A large job's steps keep their text at screen size when zoomed out. */
export function zoomStyle(z: number, large: boolean) {
  const far = large && z < 0.83;
  return { far, tiny: far && z < 0.55 };
}

/** The zoom Fit takes: a very large job scrolls rather than shrinking its names away. */
export const fitZoom = (scale: number, large: boolean) => Math.max(large ? 0.55 : 0, Math.min(1.35, scale));

/** Where to scroll so that a step is in view, clear of the controls. */
export function showScroll(card: Point, z: number, view: { left: number; top: number; width: number; height: number }) {
  let { left, top } = view;
  const right = (card.x + NW) * z + 20, bottom = (card.y + NH) * z + FREE.bottom;
  if (right > left + view.width) left = right - view.width;
  if (card.x * z - 20 < left) left = card.x * z - 20;
  if (bottom > top + view.height) top = bottom - view.height;
  if (card.y * z - FREE.top < top) top = card.y * z - FREE.top;
  return { left, top };
}

/**
 * Where a dragged step goes, as the job keeps it. The pointer and the grip from
 * the step's corner are canvas units. A source or a table stays in its column.
 */
export function dragSpot(band: Band, pointer: Point, grip: Point, size: { width: number; height: number }) {
  const at = fromView({
    x: clamp(pointer.x - grip.x, 0, size.width - NW),
    y: clamp(pointer.y - grip.y, 0, size.height - NH),
  });
  const x = Math.max(6, at.x);
  return band === "tr" ? { x, y: Math.max(B1 + 16, at.y) } : { x };
}
