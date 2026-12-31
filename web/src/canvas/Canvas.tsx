// The two places of the canvas inside .vb: Cards draws #emptySteps, #vw, the
// step bar (#lbs), the zoom and the small map; Icons draws the search and #overview.
import { outputsOf } from "../core/graph";
import { has } from "../core/can.ts";
import { savedTogether } from "../core/fold.ts";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { fill, t } from "../core/i18n.ts";
import { closeWide } from "../core/code-files.ts";
import { Card, type CardHandlers } from "./Card.tsx";
import { rowChange, type Counts } from "../core/rowChange.ts";
import { stepRows } from "../core/outcome.ts";
import { graphKey } from "../core/store.ts";
import { flow } from "../flow/state.ts";
import { cardDetail, cardView, station, stepReady, type Band } from "./cards.ts";
import { B1, CY, EDGE, NH, NW, curve, dragSpot, fromView, lineWidth, nearInput, positionRows, route, toView, toolSpot, type Spot } from "./layout.ts";
import { Dock } from "./Dock.tsx";
import { FilesButton } from "./FilesButton.tsx";
import { MiniMap } from "./MiniMap.tsx";
import { cardMark, edgeMark, markClasses } from "./lineage.ts";
import { LineTable, Line, LineTools, type LineHandlers } from "./Line.tsx";
import type { CanvasActions, CanvasModel } from "./model.ts";
import { Finder, Strips } from "./Overview.tsx";
import { findSteps, isLarge, overview } from "./overview.ts";
import { Station } from "./Station.tsx";
import type { View } from "./view.ts";

interface Props {
  model: CanvasModel;
  actions: CanvasActions;
  view: View;
}

const BANDS: Band[] = ["co", "tr", "sv"];

/** Where the steps lie: as the job keeps them, and as they are seen. */
function spotsOf(model: CanvasModel) {
  const kept = Object.keys(model.steps).map((key) => {
    const s = model.steps[key];
    return { key, x: s.x, y: s.y, band: model.bandOf(s.t) };
  });
  // Collect and serve keep their rows, which are the outer columns here.
  positionRows(kept);
  const spots: (Spot & { key: string })[] = kept.map((s) => ({ ...s, ...toView(s) }));
  return { kept, spots, spotOf: new Map(spots.map((s) => [s.key, s])) };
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
    cv = useRef<HTMLDivElement>(null);
  const latest = useRef({ model, actions });
  latest.current = { model, actions };
  const [trail, setTrail] = useState<string>();
  // The line under the pointer, and the card which a dragged line would join.
  const [over, setOver] = useState<number | null>(null);
  const [aim, setAim] = useState<string>();
  const executing = !!model.live || model.localRun;
  // Who may only look moves nothing, and is offered nothing to add or take away.
  const edits = has("jobs.edit");
  const keys = Object.keys(model.steps);

  const { kept, spots, spotOf } = spotsOf(model);
  const keptRef = useRef(kept);
  keptRef.current = kept;
  view.spots = spots;
  view.live = executing;
  view.selectedSpot = model.selected ? (spotOf.get(model.selected) ?? null) : null;

  // The card handlers, one object for the life of the canvas.
  const drag = useRef<{ key: string; moved: boolean; out: boolean; press: { x: number; y: number }; grip: { x: number; y: number }; el: HTMLElement } | null>(null);
  /** The card under the pointer, or the one whose input dot is close by. */
  const cardAt = (e: { clientX: number; clientY: number }) =>
    document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>(".n")?.dataset.k ??
    nearInput(view.point(e), (view.spots as (Spot & { key: string })[]).filter((s) => latest.current.model.takesInput(latest.current.model.steps[s.key].t)), 16 / view.z)?.key;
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
        if (e.key === "+" && has("jobs.edit") && model.bandOf(model.steps[key].t) !== "sv") {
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
          out: has("jobs.edit") && (e.target as Element).classList.contains("out"),
          press: { x: e.clientX, y: e.clientY },
          grip: { x: p.x - spot.x, y: p.y - spot.y },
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
        // A hand which only presses moves a few points of the screen, whatever the zoom: that is no
        // drag. More from the plus, which is small and pressed rather than aimed at.
        if (!d.moved && Math.hypot(e.clientX - d.press.x, e.clientY - d.press.y) <= (d.out ? 10 : 4)) return;
        if (!has("jobs.edit")) return;
        if (d.out) d.moved = true;
        const spot = view.spots.find((s) => (s as Spot & { key: string }).key === d.key)!;
        if (d.out)
          return flushSync(() => {
            const to = d.moved ? cardAt(e) : undefined;
            setAim(to !== d.key && to && model.takesInput(model.steps[to].t) ? to : undefined);
            setTrail(curve(spot.x + NW / 2 + EDGE, spot.y + CY, p.x, p.y));
          });
        view.elements!.vw.style.overflowX = "auto";
        view.autoFit = false;
        d.moved = true;
        const to = dragSpot(model.bandOf(model.steps[d.key].t), p, d.grip, view.size());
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
            const at = fromView({ x: p.x - NW / 2, y: p.y - CY });
            return actions.next(d.key, e.clientX, e.clientY, d.el, [at.x, Math.max(B1 + 16, at.y)]);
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
      take: (index) => {
        flushSync(() => latest.current.actions.choose(latest.current.model.edges[index][1]));
        document.querySelector<HTMLElement>(`#ins select[data-line="${index}"]`)?.focus();
      },
      busy: () => latest.current.model.busy,
    }),
    [view],
  );

  useLayoutEffect(() => {
    view.elements = { box: vw.current!.parentElement!, vw: vw.current!, sz: sz.current!, cv: cv.current! };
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
    const large = isLarge(keptRef.current, {
      boxWidth: parent.clientWidth,
      boxHeight: parent.clientHeight,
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
  // The rows and columns of a step: of the last run, else of a preview of the job as it is now.
  const previewed = Object.keys(flow.steps).length > 0 && flow.graph === graphKey();
  const counts = (k: string | undefined): Counts | undefined => {
    if (k === undefined) return undefined;
    const record = model.steps[k]?.record as any, rows = record ? stepRows(record) : null;
    if (rows != null) return { rows, columns: record.columns };
    const seen = previewed ? flow.steps[k] : undefined;
    return seen?.state === "ok" && seen.whole !== false ? seen : undefined;
  };
  const changeWords = { rows: t("changeRows"), columnsOne: t("changeColumn"), columns: t("changeColumns") };
  const cards = keys.map((key) => {
    const step = model.steps[key],
      spot = spotOf.get(key)!;
    const v = cardView({
      key,
      step,
      band: spot.band,
      state: model.states[key] || "new",
      selected: key === model.selected,
      takesInput: model.takesInput(step.t),
      hasOutput: outputs.has(key),
      inputs: inputs.get(key) ?? [],
      nameOf,
      words: model.words,
      written: model.written(key),
      // Until the run is first heard of, `live` says only that it starts.
      starting: model.localRun && (!model.live || !!model.live.starting),
      live: model.live ?? undefined,
      unfinished: executing ? "" : model.unfinished(key),
      changed: model.changed(key),
      mark: executing ? undefined : model.marks[key],
      change: executing ? undefined : (alone) => rowChange(step.t, counts(key), counts(inputs.get(key)?.[0]), changeWords, alone),
    });
    const { key: _, station: drawing, ...rest } = v;
    const mark = cardMark(model.lineage, key);
    return (
      <Card
        key={key}
        {...rest}
        {...(!edits && { output: null, shortcut: undefined, unfinished: false })}
        id={key}
        band={drawing.band}
        symbol={drawing.symbol}
        box={drawing.box}
        drawing={drawing.style}
        left={spot.x}
        top={spot.y}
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
    const path = route(from, to, spots),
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
        {...toolSpot(path, spots)}
        add={model.steps[a].t !== "chk"}
        on={chosen === i}
        over={over === i}
        label={fill(t("beforeStep"), { name: model.steps[b].n })}
        cutLabel={fill(t("lineCut"), { before: model.steps[a].n, after: model.steps[b].n })}
        handlers={lineHandlers}
      />,
    );
    const tables = outputsOf(model.steps[a]);
    if (tables.length) {
      const at = toolSpot(path, spots), taken = model.edges[i][2];
      tools.push(<LineTable key={key + ">t"} index={i} x={at.x} y={at.y - 24} table={taken && tables.includes(taken) ? taken : ""} handlers={lineHandlers} />);
    }
    // Over the others, which can cross it.
    if (chosen === i) top = <path className="e on" d={d} />;
    return (
      <Line
        key={key}
        index={i}
        d={d}
        width={lineWidth(model.steps[a].r)}
        className={`e ${done ? "finished" : ""} ${chosen === i ? "on" : ""} ${over === i ? "over" : ""} ${model.busy && model.states[b] === "run" ? "go" : ""}`}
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

  // Adding.
  const addInBand = (band: Band, button: HTMLElement) => {
    if (model.busy || model.live) return;
    actions.addInBand(band, () => view.middle(), button);
  };
  const pressBand = (band: Band) => view.elements?.box.querySelectorAll<HTMLElement>("#lbs .lb")[BANDS.indexOf(band)]?.click();

  return (
    <>
      <div id="emptySteps" hidden={!edits || !model.opened || !!keys.length || executing}>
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
              {savedTogether(model.steps, model.edges).map((loads) => {
                const spots_ = loads.map((k) => spotOf.get(k)).filter((x) => !!x);
                if (spots_.length < 2) return null;
                const x = Math.max(...spots_.map((p) => p.x)) + NW + 8, ys = spots_.map((p) => p.y), from = Math.min(...ys) + 8, to = Math.max(...ys) + NH - 8;
                return (
                  <g key={loads.join()} className="colSaved">
                    <path d={`M${x} ${from}h10q6 0 6 6V${to - 6}q0 6 -6 6h-10`} />
                    <rect x={x + 24} y={(from + to) / 2 - 12} width={72} height={24} rx={12} />
                    <text x={x + 60} y={(from + to) / 2 + 4}>{t("colSaved")}</text>
                  </g>
                );
              })}
              {top}
              {edits && !executing && tools}
              {trail && <path className="e on" style={{ strokeWidth: 2 }} d={trail} />}
            </svg>
            {cards}
          </div>
        </div>
      </div>
      {edits && <Dock view={view} model={model} actions={actions} onAdd={addInBand} />}
      <div className="zm">
        {edits && (
          <button id="autoLayout" disabled={model.busy || executing || !keys.length} onClick={() => actions.tidy()}>
            {t("tidy")}
          </button>
        )}
        <span className="zoom">
          <button id="zo" aria-label={t("zoomOut")} onClick={() => view.step(-0.1)}>
            −
          </button>
          <span id="zp" aria-hidden="true">
            {Math.round(view.z * 100)}%
          </span>
          <button id="zi" aria-label={t("zoomIn")} onClick={() => view.step(0.1)}>
            +
          </button>
          <button id="zf" onClick={view.fit}>
            {t("fit")}
          </button>
        </span>
      </div>
      <MiniMap view={view} />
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
  const pressBand = (band: Band) => view.elements?.box.querySelectorAll<HTMLElement>("#lbs .lb")[BANDS.indexOf(band)]?.click();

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
  // The search stands over the cards; in the icon view it heads the icons.
  const onCards = !overviewShown;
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
      {onCards && (
        <div className="topLeft">
          {has("jobs.edit") && <FilesButton view={view} off={executing || model.busy} />}
          {finder}
        </div>
      )}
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
        closeWide();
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
