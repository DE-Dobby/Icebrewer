// The bar of steps below the canvas. A press adds a step, as before; dragged
// onto the canvas it goes where it is let go, and between two steps where it is
// let go on their line. The three .lb buttons open the menus which hold every
// kind of a band (the third adds a table at once).
import { useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import { t } from "../core/i18n.ts";
import { station, type Band } from "./cards.ts";
import type { CanvasActions, CanvasModel } from "./model.ts";
import { addLabel, BAND_NAMES } from "./Overview.tsx";
import { Station } from "./Station.tsx";
import type { View } from "./view.ts";

const SOURCES = ["file", "db", "collect"], TRANSFORMS = ["cols", "filt", "join", "agg", "dd", "union", "chk", "sql", "py"];

/** The steps which give up their place where the flow is narrow, the first
 * first. Each stays behind its band's three dots. What people look for, SQL and
 * Python among it, stays as long as it can, and a table is always to be seen. */
const LEAVE = ["dd", "union", "chk", "db", "file", "collect", "py", "sql", "agg", "join", "filt", "cols"];

/** Fit the bar into the flow: closer together first, then fewer buttons. */
function fit(bar: HTMLElement) {
  const flow = bar.parentElement!.clientWidth, leaving = LEAVE.map((kind) => bar.querySelector<HTMLElement>(`[data-kind="${kind}"]`)!);
  bar.classList.remove("tight");
  for (const button of leaving) button.hidden = false;
  // A window narrower than this scrolls the bar.
  if (!flow || innerWidth < 900) return;
  // The bar is never wider than the flow leaves it: what does not fit shows in what it holds.
  const wide = () => bar.scrollWidth > bar.clientWidth + 1 || bar.offsetWidth > flow - 24;
  if (wide()) bar.classList.add("tight");
  for (const button of leaving) {
    if (!wide()) break;
    button.hidden = true;
  }
}

interface Drag {
  kind: string;
  x: number;
  y: number;
  /** The line under the pointer which would take the step. */
  line: number | null;
  over: boolean;
}

export function Dock({ view, model, actions, onAdd }: {
  view: View;
  model: CanvasModel;
  actions: CanvasActions;
  onAdd: (band: Band, button: HTMLElement) => void;
}) {
  const [drag, setDrag] = useState<Drag | null>(null);
  const held = useRef<{ kind: string; x: number; y: number; moved: boolean } | null>(null);
  const dropped = useRef(false);
  const bar = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = bar.current!, watch = new ResizeObserver(() => fit(element));
    watch.observe(element.parentElement!);
    fit(element);
    // The names are wider in the page's own font, which may come later.
    void document.fonts.ready.then(() => element.isConnected && fit(element));
    return () => watch.disconnect();
  }, []);
  const executing = !!model.live || model.localRun;
  const off = executing || model.busy;

  /** What a release here would do. */
  const at = (kind: string, x: number, y: number): Drag => {
    const under = document.elementsFromPoint(x, y);
    const over = !under.some((e) => e.id === "lbs") && under.some((e) => e.id === "vw");
    const line = over ? under.find((e) => e.classList.contains("hit")) : undefined;
    const index = line ? Number((line as SVGElement).dataset.i) : null;
    return { kind, x, y, over, line: index !== null && actions.fits(kind, index) ? index : null };
  };
  const mark = (line: number | null) => {
    view.elements?.cv.querySelectorAll(".e.drop").forEach((e) => e.classList.remove("drop"));
    if (line !== null) view.elements?.cv.querySelector(`.hit[data-i="${line}"]`)?.previousElementSibling?.classList.add("drop");
  };
  const end = () => {
    held.current = null;
    mark(null);
    setDrag(null);
    removeEventListener("keydown", cancel.current, true);
  };
  const cancel = useRef((e: KeyboardEvent) => {
    if (e.key !== "Escape" || !held.current?.moved) return;
    e.preventDefault();
    e.stopPropagation();
    dropped.current = true;
    end();
  });

  const handlers = (kind: string) => ({
    onPointerDown: (e: PointerEvent<HTMLButtonElement>) => {
      dropped.current = false;
      if (off || e.button) return;
      held.current = { kind, x: e.clientX, y: e.clientY, moved: false };
      e.currentTarget.setPointerCapture(e.pointerId);
      addEventListener("keydown", cancel.current, true);
    },
    onPointerMove: (e: PointerEvent) => {
      const h = held.current;
      if (!h) return;
      if (!e.buttons) return end();
      h.moved ||= Math.hypot(e.clientX - h.x, e.clientY - h.y) > 6;
      if (!h.moved) return;
      const next = at(h.kind, e.clientX, e.clientY);
      mark(next.line);
      setDrag(next);
    },
    onPointerUp: (e: PointerEvent) => {
      const h = held.current;
      if (!h) return;
      end();
      if (!h.moved) return;
      // The click which follows a drag adds nothing.
      dropped.current = true;
      const to = at(h.kind, e.clientX, e.clientY);
      if (to.over) actions.drop(h.kind, view.point(e), to.line);
    },
    onPointerCancel: end,
  });

  const step = (kind: string, band: Band) => (
    <button
      key={kind}
      type="button"
      className="dk"
      data-kind={kind}
      disabled={executing}
      aria-label={t("addStep") + " " + actions.kindName(kind)}
      onClick={(e) => {
        if (!dropped.current && !off) actions.addKind(kind, e.currentTarget);
        dropped.current = false;
      }}
      {...handlers(kind)}
    >
      <Station {...station(band, kind, "new")} />
      <span>{actions.kindName(kind)}</span>
    </button>
  );
  const more = (band: Band) => (
    <button
      type="button"
      className={`lb ${band}`}
      aria-haspopup="menu"
      data-g={BAND_NAMES[band]()}
      aria-label={addLabel(band)}
      title={addLabel(band)}
      disabled={executing}
      onClick={(e) => onAdd(band, e.currentTarget)}
    >
      <i aria-hidden="true">•••</i>
    </button>
  );

  return (
    <>
      <div id="lbs" ref={bar}>
        {SOURCES.map((k) => step(k, "co"))}
        {more("co")}
        <span className="sep" />
        {TRANSFORMS.map((k) => step(k, "tr"))}
        {more("tr")}
        <span className="sep" />
        <button
          type="button"
          className="lb sv dk"
          data-kind="load"
          data-g={BAND_NAMES.sv()}
          aria-label={addLabel("sv")}
          disabled={executing}
          onClick={(e) => {
            if (!dropped.current && !off) onAdd("sv", e.currentTarget);
            dropped.current = false;
          }}
          {...handlers("load")}
        >
          <Station {...station("sv", "load", "new")} />
          <span>{actions.kindName("load")}</span>
        </button>
      </div>
      {drag && (
        <div className="dragged" style={{ left: drag.x, top: drag.y }}>
          <Station {...station(drag.kind === "load" ? "sv" : SOURCES.includes(drag.kind) ? "co" : "tr", drag.kind, "new")} />
          {drag.line !== null && <span role="status">{t("dropHere")}</span>}
        </div>
      )}
    </>
  );
}
