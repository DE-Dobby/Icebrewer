// How the canvas is looked at: zoom, row stretch, cards or icons, the search.
// The canvas writes its own sizes to the elements, so that what follows on the
// next line can measure them.
import { bandY, B1, buttonTops, canvasSize, fitBox, fitZoom, MAX_ZOOM, MIN_ZOOM, clamp, rowStretch, showScroll, viewY, W, H, zoomStyle, type Point } from "./layout.ts";
import { fitNames, isLong, wrapParts } from "./names.ts";

export interface Elements {
  box: HTMLElement;
  vw: HTMLElement;
  sz: HTMLElement;
  cv: HTMLElement;
  lbs: HTMLElement;
}

export function createView() {
  let version = 0;
  const listeners = new Set<() => void>();
  const view = {
    z: 1,
    rowScale: 1,
    autoFit: true,
    expanded: true,
    large: false,
    /** So large that the search stays within reach on the cards. */
    crowded: false,
    search: "",
    fromFinder: false,
    elements: null as Elements | null,
    spots: [] as Point[],
    b2: 386,
    previewed: false,
    live: false,
    selected: null as string | null,
    subscribe: (f: () => void) => (listeners.add(f), () => void listeners.delete(f)),
    read: () => version,
    changed() {
      version++;
      listeners.forEach((f) => f());
    },

    size: () => canvasSize(view.spots, view.b2, view.rowScale),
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
      // Paint all three bands together so fractional zoom cannot leave seams.
      style.setProperty("--transform-y", bandY(B1, view.rowScale) + "px");
      style.setProperty("--serve-y", bandY(view.b2, view.rowScale) + "px");
      el.box.classList.toggle("overview", view.large && !view.expanded);
      el.cv.classList.toggle("previewing", view.previewed);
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
      const buttons = [...el.lbs.children] as HTMLElement[];
      const tops = buttonTops(
        [0, B1, view.b2].map((y) => bandY(y, view.rowScale)),
        buttons.map((b) => b.offsetHeight),
        view.z,
        el.vw.scrollTop,
        el.vw.clientHeight,
      );
      buttons.forEach((b, i) => (b.style.top = tops[i] + "px"));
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
      const gutter = Math.max(...[...el.lbs.children].map((b) => (b as HTMLElement).offsetLeft + (b as HTMLElement).offsetWidth)) + 10;
      return fitBox(view.spots, el.vw.clientWidth, el.vw.clientHeight, gutter);
    },
    fit() {
      view.autoFit = true;
      const box = view.fitBox(),
        el = view.elements;
      if (!box || !el) return;
      const { gutter, x, y, X, scale } = box;
      view.zoom(fitZoom(scale, view.large));
      const stretch = rowStretch(box, view.z);
      if (stretch !== view.rowScale) {
        view.rowScale = stretch;
        view.apply();
        view.changed();
      }
      // Keep horizontal scrolling if the minimum zoom still clips the graph.
      if ((X - x) * view.z + gutter <= el.vw.clientWidth) el.vw.style.overflowX = "hidden";
      el.vw.scrollTo(
        x * view.z - Math.max(gutter, (el.vw.clientWidth - (X - x) * view.z) / 2),
        viewY(y, view.rowScale) * view.z - 20,
      );
    },
    /** Scrolls a card into view, clear of the zoom buttons. */
    show(spot: Point | undefined) {
      const el = view.elements;
      if (!el || !spot) return;
      const to = showScroll(spot, view.z, view.rowScale, {
        left: el.vw.scrollLeft,
        top: el.vw.scrollTop,
        width: el.vw.clientWidth,
        height: el.vw.clientHeight,
      });
      el.vw.scrollLeft = to.left;
      el.vw.scrollTop = to.top;
      const control = el.box.querySelector(".zm")?.getBoundingClientRect();
      const card = el.cv.querySelector(".n.s")?.getBoundingClientRect();
      if (card && control?.width && card.right >= control.left && card.bottom >= control.top)
        el.vw.scrollLeft += card.right - control.left + 10;
    },
    selectedSpot: null as Point | null,
    keepVisible() {
      if (view.selectedSpot && !(view.large && !view.expanded)) view.show(view.selectedSpot);
    },
    centre(spot: Point) {
      const el = view.elements;
      if (!el) return;
      view.zoom(1);
      el.vw.scrollTo(spot.x + W / 2 - el.vw.clientWidth / 2, viewY(spot.y, view.rowScale) + H / 2 - el.vw.clientHeight / 2);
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
  };
  return view;
}
export type View = ReturnType<typeof createView>;
