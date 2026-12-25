// The two places of the canvas inside .vb: Cards draws #emptySteps, #vw, #lbs
// and .zm, Icons draws the search and #overview.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { fill, t } from "../core/i18n.ts";
import { Card, type CardHandlers } from "./Card.tsx";
import { cardDetail, cardView, station, stepReady, type Band } from "./cards.ts";
import { curve, dragSpot, graphY, H, B1, W, lineWidth, nearInput, positionRows, route, toolSpot, viewY, type Spot } from "./layout.ts";
import { cardMark, edgeMark, markClasses } from "./lineage.ts";
import { Line, LineTools, type LineHandlers } from "./Line.tsx";
import type { CanvasActions, CanvasModel } from "./model.ts";
import { addLabel, BAND_NAMES, Finder, Strips } from "./Overview.tsx";
import { findSteps, isLarge, overview } from "./overview.ts";
import { Station } from "./Station.tsx";
import type { View } from "./view.ts";

interface Props {
  model: CanvasModel;
  actions: CanvasActions;
  view: View;
}

const BANDS: Band[] = ["co", "tr", "sv"];

/** Where the steps lie as they are seen: collect and serve in their fixed rows. */
function spotsOf(model: CanvasModel) {
  const spots: (Spot & { key: string })[] = Object.keys(model.steps).map((key) => {
    const s = model.steps[key];
    return { key, x: s.x, y: s.y, band: model.bandOf(s.t) };
  });
  return { spots, b2: positionRows(spots), spotOf: new Map(spots.map((s) => [s.key, s])) };
}

const linked = (model: CanvasModel) => {
  const inputs = new Map<string, string[]>(),
    outputs = new Set<string>();
  for (const [a, b] of model.edges) {
    outputs.add(a);
    (inputs.get(b) ?? inputs.set(b, []).get(b)!).push(a);
  }
  return { inputs, outputs };
};

/** Which line is meant where several lie under the pointer: the closest one. */
function nearestLine(e: { clientX: number; clientY: number }, view: View) {
  const hits = document.elementsFromPoint(e.clientX, e.clientY).filter((x) => x.classList.contains("hit")) as SVGPathElement[];
  if (hits.length < 2) return hits.length ? Number(hits[0].dataset.i) : null;
  const at = view.point(e);
  const far = (path: SVGPathElement) => {
    const length = path.getTotalLength(), steps = Math.max(24, Math.min(200, length / 4));
    let least = Infinity;
    for (let i = 0; i <= steps; i++) {
      const p = path.getPointAtLength((length * i) / steps);
      least = Math.min(least, Math.hypot(p.x - at.x, p.y - at.y));
    }
    return least;
  };
  const [first] = hits.map((path) => ({ path, d: far(path) })).sort((a, b) => a.d - b.d);
  return Number(first.path.dataset.i);
}

export function Cards({ model, actions, view }: Props) {
  useSyncExternalStore(view.subscribe, view.read);
  const vw = useRef<HTMLDivElement>(null),
    sz = useRef<HTMLDivElement>(null),
    cv = useRef<HTMLDivElement>(null),
    lbs = useRef<HTMLDivElement>(null);
  const latest = useRef({ model, actions });
  latest.current = { model, actions };
  const [trail, setTrail] = useState<string>();
  // The line under the pointer, and the card which a dragged line would join.
  const [over, setOver] = useState<number | null>(null);
  const [aim, setAim] = useState<string>();
  const executing = !!model.live || model.localRun;
  const keys = Object.keys(model.steps);

  const { spots, b2, spotOf } = spotsOf(model);
  view.spots = spots;
  view.b2 = b2;
  view.previewed = model.previewed && !executing;
  view.live = executing;
  view.selectedSpot = model.selected ? (spotOf.get(model.selected) ?? null) : null;

  // The card handlers, one object for the life of the canvas.
  const drag = useRef<{ key: string; moved: boolean; out: boolean; start: { x: number; y: number }; grip: { x: number; y: number }; el: HTMLElement } | null>(null);
  /** The card under the pointer, or the one whose input dot is close by. */
  const cardAt = (e: { clientX: number; clientY: number }) =>
    document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>(".n")?.dataset.k ??
    nearInput(view.point(e), (view.spots as (Spot & { key: string })[]).filter((s) => latest.current.model.takesInput(latest.current.model.steps[s.key].t)), view.rowScale, 16 / view.z)?.key;
  const handlers = useMemo<CardHandlers>(
    () => ({
      onClick: (key) => {
        if (latest.current.model.live) latest.current.actions.inspect(key);
      },
      onKeyDown: (key, e) => {
        const { model, actions } = latest.current;
        if (model.live || model.localRun) {
          if (model.live && ["Enter", " "].includes(e.key)) {
            e.preventDefault();
            actions.inspect(key);
          }
          return;
        }
        if (e.key === "+" && model.bandOf(model.steps[key].t) !== "sv") {
          e.preventDefault();
          const r = e.currentTarget.getBoundingClientRect();
          return actions.next(key, r.right + 8, r.top, e.currentTarget);
        }
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          flushSync(() => actions.choose(key));
          document.querySelector<HTMLElement>("#lineage button")?.focus();
        }
      },
      onPointerDown: (key, e) => {
        const { model } = latest.current;
        if (model.busy || model.live) return;
        e.preventDefault();
        const p = view.point(e),
          spot = view.spots.find((s) => (s as Spot & { key: string }).key === key)!;
        drag.current = {
          key,
          moved: false,
          out: (e.target as Element).classList.contains("out"),
          start: p,
          grip: { x: p.x - spot.x, y: p.y - viewY(spot.y, view.rowScale) },
          el: e.currentTarget,
        };
        e.currentTarget.setPointerCapture(e.pointerId);
      },
      onPointerMove: (e) => {
        const d = drag.current;
        if (!d) return;
        // The release never came here, as when the held card was taken away.
        if (!e.buttons) {
          drag.current = null;
          setAim(undefined);
          return setTrail(undefined);
        }
        const { model, actions } = latest.current;
        const p = view.point(e);
        if (Math.hypot(p.x - d.start.x, p.y - d.start.y) > 6) {
          d.moved = true;
          if (!d.out) view.autoFit = false;
        }
        const spot = view.spots.find((s) => (s as Spot & { key: string }).key === d.key)!;
        if (d.out)
          return flushSync(() => {
            const to = d.moved ? cardAt(e) : undefined;
            setAim(to !== d.key && to && model.takesInput(model.steps[to].t) ? to : undefined);
            setTrail(curve(spot.x + W / 2, viewY(spot.y, view.rowScale) + H, p.x, p.y));
          });
        view.elements!.vw.style.overflowX = "auto";
        d.moved = true;
        const to = dragSpot(model.bandOf(model.steps[d.key].t), p, d.grip, view.size(), view.rowScale);
        flushSync(() => actions.move(d.key, to.x, to.y));
      },
      onPointerUp: (e) => {
        const d = drag.current;
        if (!d) return;
        drag.current = null;
        setTrail(undefined);
        setAim(undefined);
        const { actions } = latest.current;
        if (d.out) {
          const target = cardAt(e);
          if (!d.moved) {
            flushSync(actions.redraw);
            return actions.next(d.key, e.clientX + 14, e.clientY - 10, d.el);
          }
          if (target) actions.link(d.key, target);
          else {
            const p = view.point(e);
            flushSync(actions.redraw);
            return actions.next(d.key, e.clientX, e.clientY, d.el, [p.x - W / 2, Math.max(B1 + 16, graphY(p.y, view.rowScale))]);
          }
        } else flushSync(() => actions.choose(d.key));
        flushSync(actions.redraw);
        view.focusSelected();
      },
      onPointerCancel: () => {
        drag.current = null;
        setTrail(undefined);
        setAim(undefined);
        latest.current.actions.redraw();
      },
    }),
    [view],
  );
  const lineHandlers = useMemo<LineHandlers>(
    () => ({
      choose: (index, e) => {
        flushSync(() => latest.current.actions.chooseLine(nearestLine(e, view) ?? index));
        view.elements?.cv.querySelector<SVGElement>(".pl.on,.px.on")?.focus({ preventScroll: true });
      },
      over: (index, e) => setOver(index !== null && e ? (nearestLine(e, view) ?? index) : index),
      cut: (index) => {
        setOver(null);
        flushSync(() => latest.current.actions.cut(index));
      },
      insert: (index, x, y, opener) => latest.current.actions.between(index, x, y, opener),
      busy: () => latest.current.model.busy,
    }),
    [view],
  );

  useLayoutEffect(() => {
    view.elements = { box: vw.current!.parentElement!, vw: vw.current!, sz: sz.current!, cv: cv.current!, lbs: lbs.current! };
    // The first size.
    view.zoom(view.z);
    const sizes = new ResizeObserver(() => (view.autoFit ? view.fit() : view.keepVisible()));
    sizes.observe(vw.current!);
    document.fonts?.ready.then(view.refit);
    return () => {
      sizes.disconnect();
      view.elements = null;
    };
  }, [view]);

  // Whether the job is too large for cards to be read (studio.html studio()).
  const judge = useCallback(() => {
    const el = view.elements;
    if (!el) return;
    const parent = el.box;
    const large = isLarge(view.spots, {
      boxWidth: parent.clientWidth,
      // The panel below takes room, and is no reason to show icons.
      boxHeight: parent.clientHeight + (document.getElementById("dock")?.offsetHeight ?? 0),
      windowWidth: innerWidth,
      narrow: matchMedia("(max-width:600px)").matches,
    });
    const crowded = large && (view.fitBox()?.scale ?? 1) < 0.55;
    if (large !== view.large || crowded !== view.crowded) {
      view.large = large;
      view.crowded = crowded;
      view.changed();
    }
  }, [view]);
  useEffect(() => {
    const resized = () => {
      judge();
      view.changed();
      if (view.autoFit) view.fit();
      else view.keepVisible();
    };
    addEventListener("resize", resized);
    return () => removeEventListener("resize", resized);
  }, [view, judge]);

  useLayoutEffect(() => {
    view.apply();
  });
  // And after the icons, behind which the cards have no size to measure.
  useLayoutEffect(judge, [judge, model.drawn, view.expanded]);
  // The old page made new cards and lines in every draw, so the mark which a
  // menu leaves on its opener went with them.
  useLayoutEffect(() => {
    view.elements?.cv.querySelectorAll("[aria-expanded]").forEach((e) => e.removeAttribute("aria-expanded"));
  }, [view, model.drawn]);
  useLayoutEffect(() => {
    if (view.autoFit) view.fit();
  }, [view, model.drawn, view.large]);

  // Cards.
  const { inputs, outputs } = linked(model);
  const nameOf = (k: string) => model.steps[k]?.n;
  const tied = model.edges[over ?? model.line ?? -1];
  const cards = keys.map((key) => {
    const step = model.steps[key],
      spot = spotOf.get(key)!;
    const v = cardView({
      key,
      step,
      band: spot.band,
      state: (!executing && model.marks[key]?.state) || model.states[key] || "new",
      selected: key === model.selected,
      takesInput: model.takesInput(step.t),
      hasOutput: outputs.has(key),
      inputs: inputs.get(key) ?? [],
      nameOf,
      words: model.words,
      previewed: model.previewed,
      written: model.written(key),
      // Until the run is first heard of, `live` says only that it starts.
      starting: model.localRun && (!model.live || !!model.live.starting),
      live: model.live ?? undefined,
      unfinished: executing ? "" : model.unfinished(key),
      changed: model.changed(key),
      mark: executing ? undefined : model.marks[key],
      calculating: !executing && model.calculating === key,
    });
    const { key: _, station: drawing, ...rest } = v;
    const mark = cardMark(model.lineage, key);
    return (
      <Card
        key={key}
        {...rest}
        id={key}
        band={drawing.band}
        symbol={drawing.symbol}
        box={drawing.box}
        drawing={drawing.style}
        left={spot.x}
        top={viewY(spot.y, view.rowScale)}
        trace={markClasses(mark) + (tied?.includes(key) ? " tied" : "") + (aim === key ? " aim" : "")}
        description={mark.role ? (mark.role === "value" ? t("lineValue") : t("lineInfluence")) : undefined}
        handlers={handlers}
      />
    );
  });

  // Lines.
  const chosen = model.line !== null && model.edges[model.line] ? model.line : null;
  const tools: React.ReactNode[] = [];
  let top: React.ReactNode = null;
  const lines = model.edges.map(([a, b], i) => {
    const from = spotOf.get(a)!,
      to = spotOf.get(b)!;
    const path = route(from, to, spots, view.rowScale, view.size().width),
      [d] = path;
    const done = model.live
      ? model.live.matched && stepReady(model.live.steps[a])
      : !model.localRun && model.states[a] === "ok";
    // A join can take one step twice.
    const key = a + ">" + b + (model.edges.findIndex((e) => e[0] === a && e[1] === b) === i ? "" : ">" + i);
    tools.push(
      <LineTools
        key={key}
        index={i}
        {...toolSpot(path, from, to, spots, view.rowScale)}
        add={model.steps[a].t !== "chk"}
        on={chosen === i}
        over={over === i}
        label={fill(t("beforeStep"), { name: model.steps[b].n })}
        cutLabel={fill(t("lineCut"), { before: model.steps[a].n, after: model.steps[b].n })}
        handlers={lineHandlers}
      />,
    );
    // Over the others, which can cross it.
    if (chosen === i) top = <path className="e on" d={d} />;
    return (
      <Line
        key={key}
        index={i}
        d={d}
        width={lineWidth(model.steps[a].r)}
        className={`e ${done ? "finished" : ""} ${chosen === i ? "on" : ""} ${over === i ? "over" : ""} ${model.calculating === b ? "go" : ""}`}
        trace={markClasses(edgeMark(model.lineage, a, b))}
        handlers={lineHandlers}
      />
    );
  });

  // A line which is taken away or put back takes its button with it. As on the old
  // page, the keyboard stays on the line at the same place. Read while drawing.
  const held = document.activeElement?.closest<SVGElement>("#sv [data-p]")?.dataset.p;
  useLayoutEffect(() => {
    if (held !== undefined && document.activeElement === document.body)
      view.elements?.cv.querySelector<SVGElement>(`[data-p="${held}"][tabindex="0"]`)?.focus({ preventScroll: true });
  });

  // Band buttons.
  const addInBand = (band: Band, button: HTMLElement) => {
    if (model.busy || model.live) return;
    const el = view.elements!;
    actions.addInBand(band, () => (el.vw.scrollLeft + el.vw.clientWidth / 2) / view.z - W / 2, button);
  };
  const pressBand = (band: Band) => (lbs.current!.children[BANDS.indexOf(band)] as HTMLElement).click();

  return (
    <>
      <div id="emptySteps" hidden={!model.opened || !!keys.length || executing}>
        {BANDS.map((band, i) => (
          <button key={band} className="emptyAdd" disabled={i > 0} onClick={() => pressBand(band)}>
            <Station {...station(band, ["file", "sql", "load"][i], "new")} />
            {"+ " + [t("addSource"), t("addTransform"), t("addTarget")][i]}
          </button>
        ))}
      </div>
      <div
        className="vw"
        id="vw"
        ref={vw}
        onPointerDown={(e) => {
          if (model.line !== null && !(e.target as Element).closest(".n,.hit,.tools")) actions.chooseLine(null);
        }}
        onScroll={() => {
          view.place();
          actions.scrolled(vw.current!.scrollLeft, vw.current!.scrollTop);
        }}
      >
        <div id="sz" ref={sz}>
          <div id="cv" ref={cv}>
            <svg id="sv">
              {lines}
              {top}
              {!executing && tools}
              {trail && <path className="e on" style={{ strokeWidth: 2 }} d={trail} />}
            </svg>
            {cards}
          </div>
        </div>
      </div>
      <div id="lbs" ref={lbs}>
        {BANDS.map((band) => (
          <button
            key={band}
            className={`lb ${band}`}
            aria-haspopup="menu"
            data-g={BAND_NAMES[band]()}
            aria-label={addLabel(band)}
            disabled={executing}
            onClick={(e) => addInBand(band, e.currentTarget)}
          >
            {BAND_NAMES[band]()}
            <i>+</i>
          </button>
        ))}
      </div>
      <div className="zm">
        <button id="zo" aria-label={t("zoomOut")} onClick={() => view.step(-0.1)}>
          −
        </button>
        <button id="zf" onClick={view.fit}>
          {t("fit")}
        </button>
        <button id="zi" aria-label={t("zoomIn")} onClick={() => view.step(0.1)}>
          +
        </button>
      </div>
    </>
  );
}

/** The search of a large job and, in place of the cards, its icon view. */
export function Icons({ model, actions, view }: Props) {
  useSyncExternalStore(view.subscribe, view.read);
  const { spotOf } = spotsOf(model);
  const { inputs } = linked(model);
  const executing = !!model.live || model.localRun;
  const overviewShown = view.large && !view.expanded;
  const fullOf = (k: string) => cardDetail(model.steps[k], k, inputs.get(k) ?? [], model.words).full;
  const pressBand = (band: Band) => (view.elements?.lbs.children[BANDS.indexOf(band)] as HTMLElement | undefined)?.click();

  const pickFound = (key: string) => {
    view.search = "";
    if (executing) flushSync(() => actions.inspect(key));
    else goToStep(key);
    view.changed();
  };
  const goToStep = (key: string) => {
    // Escape returns to the icon view only when the search started there.
    view.fromFinder = view.large && !view.expanded;
    view.expanded = true;
    view.autoFit = false;
    flushSync(() => {
      actions.choose(key);
      view.changed();
    });
    view.centre(view.spots.find((s) => (s as Spot & { key: string }).key === key)!);
    view.focusSelected();
  };
  // A job too large to fit keeps the search within reach on its cards.
  const onCards = !overviewShown && view.crowded;
  // Behind the cards the strips keep what they last showed, as the old page's do.
  const last = useRef<ReturnType<typeof overview> | null>(null);
  const data =
    overviewShown && view.large
      ? overview({
          steps: model.steps,
          edges: model.edges,
          bandOf: (k) => spotOf.get(k)!.band,
          states: model.states,
          selected: model.selected,
          inspected: model.inspected,
          search: view.search,
          narrow: matchMedia("(max-width:600px)").matches,
          previewed: model.previewed,
          written: model.written,
          starting: model.localRun && !model.live,
          live: model.live ?? undefined,
          fullOf,
          kind: model.words.kind,
        })
      : last.current;
  last.current = data;
  const finder = (
    <Finder
      search={view.search}
      longest={data?.longest ?? ""}
      found={onCards && view.search ? findSteps(model.steps, view.search).slice(0, 8).map((key) => ({ key, name: model.steps[key].n })) : []}
      onSearch={(value) => {
        view.search = value;
        flushSync(view.changed);
      }}
      onPick={pickFound}
      onEnter={(e) => {
        if (e.key !== "Enter" || e.nativeEvent.isComposing || e.keyCode === 229) return;
        if (!overviewShown) {
          const key = findSteps(model.steps, view.search)[0];
          if (view.search && key) {
            e.preventDefault();
            pickFound(key);
          }
          return;
        }
        const first = view.elements!.box.querySelector<HTMLElement>(".cells [data-step]");
        if (!first) return;
        if (executing) return first.click();
        goToStep(first.dataset.step!);
      }}
    />
  );

  return (
    <>
      {onCards && finder}
      <div id="overview" hidden={!overviewShown}>
        {!onCards && finder}
        <Strips data={data} onSelect={actions.inspect} onAdd={pressBand} />
      </div>
    </>
  );
}

/** The button of the top bar which changes between cards and icons. */
export function SwitchView({ view, actions }: { view: View; actions: Pick<CanvasActions, "redraw"> }) {
  useSyncExternalStore(view.subscribe, view.read);
  return (
    <button
      id="switchView"
      className="bt"
      hidden={!view.large}
      onClick={() => {
        view.fromFinder = false;
        view.expanded = !view.expanded;
        flushSync(() => {
          actions.redraw();
          view.changed();
        });
        if (view.expanded) {
          view.fit();
          view.keepVisible();
        }
      }}
    >
      {view.large ? (view.expanded ? t("summaryView") : t("graphView")) : ""}
    </button>
  );
}
