// Where the canvas puts things. No page, no React: the same numbers as index.html.
export const W = 230,
  H = 84,
  B1 = 120;

export type Band = "co" | "tr" | "sv";
export interface Point {
  x: number;
  y: number;
}
export interface Spot extends Point {
  band: Band;
}

export const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));
// Rows spread in a tall window. The graph's own numbers do not change.
export const viewY = (y: number, rowScale: number) => 18 + (y - 18) * rowScale;
export const graphY = (y: number, rowScale: number) => 18 + (y - 18) / rowScale;
export const bandY = (y: number, rowScale: number) => (y ? viewY(y - H / 2, rowScale) + H / 2 : 0);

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

export function canvasSize(spots: Point[], b2: number, rowScale: number) {
  let width = 2000;
  for (const s of spots) width = Math.max(width, s.x + W + 32);
  return { width, height: Math.max(1000, viewY(b2, rowScale) + H + 100) };
}

export const curve = (x: number, y: number, X: number, Y: number) => {
  const m = Math.max(20, Math.abs(Y - y) / 2);
  return `M${x} ${y}C${x} ${y + m} ${X} ${Y - m} ${X} ${Y}`;
};

/** A line's path and where its insert button sits. A line over rows takes a clear lane. */
export function route(
  a: Point,
  b: Point,
  all: Point[],
  rowScale: number,
  /** How wide the canvas is: a lane past the last card is still on it. */
  width: number,
): [string, number, number] {
  const x = a.x + W / 2,
    y = viewY(a.y, rowScale) + H,
    X = b.x + W / 2,
    Y = viewY(b.y, rowScale);
  const middle = (y + Y) / 2;
  const obstacles = all.filter(
    (n) => n !== a && n !== b && viewY(n.y, rowScale) < Y && viewY(n.y, rowScale) + H > y,
  );
  if (Y - y > H && obstacles.length) {
    const lanes = [x, X, ...obstacles.flatMap((n) => [n.x - 16, n.x + W + 16])];
    const lane = lanes
      .filter((v) => v >= 0 && v <= width)
      .sort((u, v) => Math.abs(u - x) - Math.abs(v - x))
      .find((v) => obstacles.every((n) => v <= n.x - 12 || v >= n.x + W + 12));
    if (lane != null) {
      const path = `M${x} ${y} C${x} ${y + 12} ${lane} ${y + 6} ${lane} ${y + 18} V${Y - 18} C${lane} ${Y - 6} ${X} ${Y - 12} ${X} ${Y}`;
      return [path, lane, middle];
    }
  }
  return [curve(x, y, X, Y), (x + X) / 2, middle];
}

/** Where a line's buttons stand: beside it, clear of the cards and of the line itself. */
export function toolSpot([d, x, middle]: [string, number, number], a: Point, b: Point, all: Point[], rowScale: number) {
  const LONG = 54, R = 12;
  const clear = (y: number, side: number) => all.every((n) => {
    const top = viewY(n.y, rowScale), near = side > 0 ? x + 6 : x - LONG;
    return y + R <= top || y - R >= top + H || near + LONG - 6 <= n.x || near >= n.x + W;
  });
  const start = viewY(a.y, rowScale) + H + 18, end = viewY(b.y, rowScale) - 18;
  // Only a line in its lane goes straight, and has the same place at every height.
  const heights = [middle, ...(d.includes(" V") ? all.flatMap((n) => [viewY(n.y, rowScale) - 18, viewY(n.y, rowScale) + H + 18]) : [])]
    .filter((y, i) => !i || (y >= start && y <= end));
  for (const y of heights) for (const side of [1, -1] as const) if (clear(y, side)) return { x, y, side };
  return { x, y: middle, side: 1 as const };
}

/** The step whose input dot is within reach of the pointer. */
export function nearInput<T extends Point>(at: Point, spots: T[], rowScale: number, reach: number): T | undefined {
  const far = (s: T) => Math.hypot(at.x - s.x - W / 2, at.y - viewY(s.y, rowScale));
  return spots.filter((s) => far(s) <= reach).sort((s, u) => far(s) - far(u))[0];
}

/** Line width by the row count shown on the card. */
export function lineWidth(rows: string | undefined): number {
  const n = +String(rows || "").replace(/\D/g, "");
  return n ? clamp(1 + Math.log10(n) * 0.65, 1.3, 4) : 1.8;
}

/** The bounds of the graph and the zoom at which all of it would fit. */
export function fitBox(spots: Point[], width: number, height: number, gutter: number) {
  if (!spots.length || !width) return;
  let x = Infinity,
    y = Infinity,
    X = -Infinity,
    Y = -Infinity;
  for (const s of spots) {
    x = Math.min(x, s.x);
    y = Math.min(y, s.y);
    X = Math.max(X, s.x + W);
    Y = Math.max(Y, s.y + H);
  }
  const wide = X - x >= 3 * W,
    inner = height - 48;
  // Leave the last slot clear of the zoom controls, even when hidden during Run.
  const rightGutter = width < 600 ? 12 : wide ? 60 : gutter;
  const scale = Math.min((width - gutter - rightGutter) / (X - x), inner / (Y - y));
  return { gutter, x, y, X, Y, wide, height: inner, scale };
}

export function rowStretch(box: NonNullable<ReturnType<typeof fitBox>>, z: number) {
  const { wide, height, y, Y } = box;
  return (wide || z === 1.35) && Y - y > H ? clamp((height / z - H) / (Y - y - H), 1, 2.6) : 1;
}

/** Tops of the three band add buttons, kept in view while the canvas scrolls. */
export function buttonTops(
  bands: number[],
  buttons: number[],
  z: number,
  scrollTop: number,
  viewHeight: number,
): number[] {
  let top = 8;
  return buttons.map((height, i) => {
    top = Math.max(top, bands[i] * z - scrollTop + 12);
    top = Math.min(top, Math.max(8, viewHeight - (3 - i) * (height + 4) - 8));
    const here = top;
    top += height + 4;
    return here;
  });
}

export const MIN_ZOOM = 0.3,
  MAX_ZOOM = 2.8;

/** A large job's cards keep their text at screen size when zoomed out. */
export function zoomStyle(z: number, large: boolean) {
  const far = large && z < 0.83;
  return { far, tiny: far && z < 0.55 };
}

/** The zoom Fit takes: a very large job scrolls rather than shrinking its names away. */
export const fitZoom = (scale: number, large: boolean) => Math.max(large ? 0.55 : 0, Math.min(1.35, scale));

/** Where to scroll so that a card is in view. */
export function showScroll(
  card: Point,
  z: number,
  rowScale: number,
  view: { left: number; top: number; width: number; height: number },
) {
  let { left, top } = view;
  const right = (card.x + W) * z + 20,
    bottom = (viewY(card.y, rowScale) + H) * z + 20;
  if (right > view.left + view.width) left = right - view.width;
  if (card.x * z < left + 80) left = card.x * z - 80;
  if (viewY(card.y, rowScale) * z < top) top = viewY(card.y, rowScale) * z - 20;
  if (bottom > top + view.height) top = bottom - view.height;
  return { left, top };
}

/** Where a dragged card goes. The pointer is in canvas units, the grip from the card's corner. */
export function dragSpot(
  band: Band,
  pointer: Point,
  grip: Point,
  canvas: { width: number; height: number },
  rowScale: number,
) {
  const x = clamp(pointer.x - grip.x, 6, canvas.width - W - 6);
  if (band !== "tr") return { x };
  return { x, y: clamp(graphY(pointer.y - grip.y, rowScale), B1 + 16, graphY(canvas.height - 200, rowScale)) };
}
