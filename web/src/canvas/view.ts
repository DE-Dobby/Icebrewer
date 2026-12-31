// How the canvas is looked at: zoom, cards or icons, the search. The canvas
// writes its own sizes to the elements, so that what follows on the next line
// can measure them. All places here are places as they are seen (layout.ts).
import { canvasSize, fitBox, fitZoom, FREE, fromView, MAX_ZOOM, MIN_ZOOM, clamp, showScroll, NW, NH, zoomStyle, type Point } from "./layout.ts";
import { fitNames, isLong, wrapParts } from "./names.ts";

export interface Elements {
  box: HTMLElement;
  vw: HTMLElement;
  sz: HTMLElement;
  cv: HTMLElement;
}

export function createView() {
  let version = 0;
  const listeners = new Set<() => void>(), placed = new Set<() => void>();
  const view = {
    z: 1,
    autoFit: true,
    expanded: true,
    large: false,
    /** So large that the search stays within reach on the cards. */
    crowded: false,
    search: "",
    fromFinder: false,
    elements: null as Elements | null,
    spots: [] as Point[],
    live: false,
    selected: null as string | null,
    /** Told when the view moves the canvas by itself, which is not the user scrolling it away. */
    moved: () => {},
    subscribe: (f: () => void) => (listeners.add(f), () => void listeners.delete(f)),
    read: () => version,
    changed() {
      version++;
      listeners.forEach((f) => f());
    },

    /** The room the canvas keeps after a drop, so that no scroll is cut off. */
    room: { width: 0, height: 0 },
    size() {
      const { width, height } = canvasSize(view.spots);
      return { width: Math.max(width, view.room.width), height: Math.max(height, view.room.height) };
    },
    /** Keeps what is seen where it is, also when the panes around the canvas make it larger. */
    hold() {
      const el = view.elements!;
      view.autoFit = false;
      view.room = { width: (el.vw.scrollLeft + innerWidth) / view.z, height: (el.vw.scrollTop + innerHeight) / view.z };
      el.vw.style.overflowX = "auto";
      view.apply();
    },
    /** Told when the canvas is scrolled or changes size: what the small map follows. */
    onPlace: (f: () => void) => (placed.add(f), () => void placed.delete(f)),
    /** Writes the sizes, the zoom and the classes of the canvas. */
    apply() {
      const el = view.elements;
      if (!el) return;
      const { width, height } = view.size(),
        { far, tiny } = zoomStyle(view.z, view.large),
        style = el.cv.style;
      style.width = width + "px";
      style.height = height + "px";
      style.transform = `scale(${view.z})`;
      style.setProperty("--z", String(view.z));
      el.sz.style.width = width * view.z + "px";
      el.sz.style.height = height * view.z + "px";
      el.box.classList.toggle("overview", view.large && !view.expanded);
      el.cv.classList.toggle("live", view.live);
      el.cv.classList.toggle("far", far);
      el.cv.classList.toggle("tiny", tiny);
      view.fitCardNames();
      view.place();
    },
    /** Fits a name again only when its text, the zoom or the card style changed. */
    fitCardNames() {
      const el = view.elements;
      if (!el || !el.vw.clientWidth) return;
      const far = el.cv.classList.contains("far"),
        style = `${view.z} ${far} ${el.cv.classList.contains("tiny")}`;
      const long: { el: HTMLElement; name: string }[] = [];
      for (const b of el.cv.querySelectorAll<HTMLElement>(".n b")) {
        const name = b.dataset.name!,
          fit = style + " " + name;
        if (b.dataset.fit === fit) continue;
        b.dataset.fit = fit;
        // A new zoom level may have room for more of the name.
        b.replaceChildren(...wrapParts(name).flatMap((part, i) => (i ? [document.createElement("wbr"), part] : [part])));
        b.removeAttribute("title");
        if (isLong(name, far)) long.push({ el: b, name });
      }
      fitNames(long, (b) => getComputedStyle(b).whiteSpace !== "nowrap");
    },
    /** Fonts which arrive late change every width. */
    refit() {
      view.elements?.cv.querySelectorAll<HTMLElement>(".n b").forEach((b) => delete b.dataset.fit);
      view.fitCardNames();
    },
    place() {
      const el = view.elements;
      if (!el) return;
      const percent = el.box.querySelector("#zp");
      if (percent) percent.textContent = Math.round(view.z * 100) + "%";
      placed.forEach((f) => f());
    },

    zoom(v: number) {
      const el = view.elements;
      if (!el) return;
      el.vw.style.overflowX = "auto";
      view.z = clamp(v, MIN_ZOOM, MAX_ZOOM);
      view.apply();
    },
    /** The buttons + and −. */
    step(by: number) {
      view.autoFit = false;
      view.zoom(view.z + by);
      view.keepVisible();
    },
    fitBox() {
      const el = view.elements;
      if (!el || !view.spots.length || !el.vw.clientWidth) return;
      // The whole box, with what scroll bars take of it: a zoom which follows the
      // bars calls them up and away again, and the canvas never stands still.
      return fitBox(view.spots, el.vw.offsetWidth, el.vw.offsetHeight);
    },
    fit() {
      view.autoFit = true;
      view.room = { width: 0, height: 0 };
      view.apply();
      const box = view.fitBox(),
        el = view.elements;
      if (!box || !el) return;
      const { x, y, X, Y, scale } = box;
      view.zoom(fitZoom(scale, view.large));
      // Keep horizontal scrolling if the minimum zoom still clips the graph.
      if ((X - x) * view.z <= el.vw.clientWidth) el.vw.style.overflowX = "hidden";
      // In the middle of what the controls leave; from the first column where it does not fit.
      const free = el.vw.clientHeight - FREE.top - FREE.bottom;
      el.vw.scrollTo(
        x * view.z - Math.max(FREE.side, (el.vw.clientWidth - (X - x) * view.z) / 2),
        y * view.z - FREE.top - Math.max(0, (free - (Y - y) * view.z) / 2),
      );
      view.moved();
    },
    /** Scrolls a card into view, clear of the controls. */
    show(spot: Point | undefined) {
      const el = view.elements;
      if (!el || !spot) return;
      const to = showScroll(spot, view.z, {
        left: el.vw.scrollLeft,
        top: el.vw.scrollTop,
        width: el.vw.clientWidth,
        height: el.vw.clientHeight,
      });
      el.vw.scrollLeft = to.left;
      el.vw.scrollTop = to.top;
      view.moved();
    },
    selectedSpot: null as Point | null,
    keepVisible() {
      if (view.selectedSpot && !(view.large && !view.expanded)) view.show(view.selectedSpot);
    },
    centre(spot: Point) {
      const el = view.elements;
      if (!el) return;
      view.zoom(1);
      el.vw.scrollTo(spot.x + NW / 2 - el.vw.clientWidth / 2, spot.y + NH / 2 - el.vw.clientHeight / 2);
    },
    focusSelected() {
      view.elements?.cv.querySelector<HTMLElement>(".n.s")?.focus({ preventScroll: true });
    },
    focusCard(key: string) {
      view.elements?.cv.querySelector<HTMLElement>(`[data-k="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
    },
    /** Canvas coordinates of a pointer. */
    point(e: { clientX: number; clientY: number }): Point {
      const r = view.elements!.cv.getBoundingClientRect();
      return { x: (e.clientX - r.left) / view.z, y: (e.clientY - r.top) / view.z };
    },
    /** The job's x of a new step which should appear in the middle of the screen. */
    middle(): number {
      const el = view.elements!;
      return fromView({ x: 0, y: (el.vw.scrollTop + el.vw.clientHeight / 2) / view.z - NH / 2 }).x;
    },
  };
  return view;
}
export type View = ReturnType<typeof createView>;
