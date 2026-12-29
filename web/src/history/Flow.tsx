import { useLayoutEffect, useRef, useState } from "react";
import { fill, t } from "../core/i18n.ts";
import { route } from "../canvas/layout.ts";
import { station } from "../canvas/cards.ts";
import { Station } from "../canvas/Station.tsx";
import { bandOf } from "../core/kinds.ts";
import type { Drawing, Side } from "./model.ts";

const bands = { collect: "co", transform: "tr", serve: "sv" } as const;
/** Below this the words under the boxes cannot be read; a wider job is scrolled. */
const SMALLEST = 0.8;

function Board({ side, drawing, zoom, gaps, onPick }: { side: Side; drawing: Drawing; zoom: number; gaps: Drawing["gaps"]; onPick: (id: string) => void }) {
  const at = Object.fromEntries(side.boxes.map((box) => [box.id, box]));
  return (
    <div className="hsBoard" style={{ width: drawing.width * zoom, height: drawing.height * zoom }}>
      <div style={{ width: drawing.width, height: drawing.height, transform: `scale(${zoom})` }}>
        <svg width={drawing.width} height={drawing.height} aria-hidden="true">
          {side.lines.map((line) => (
            <path key={line.from + ">" + line.to} className={line.state} d={route(at[line.from], at[line.to], side.boxes)[0]} />
          ))}
        </svg>
        {gaps.map((gap) => <i key={gap.id} className="hsGap" aria-hidden="true" style={{ left: gap.x + 45, top: gap.y + 2 }} />)}
        {side.boxes.map((box) => {
          const inside = (
            <>
              <Station {...station(bands[bandOf(box.kind)], box.kind, "")} />
              <b title={box.name}>{box.name}</b>
              <small title={box.words}>{box.words}</small>
            </>
          );
          const common = { key: box.id, className: "hsBox " + box.state, style: { left: box.x, top: box.y } };
          return box.state === "same"
            ? <div {...common}>{inside}</div>
            : <button type="button" {...common} aria-label={box.name + " · " + box.words} onClick={() => onPick(box.id)}>{inside}</button>;
        })}
      </div>
    </div>
  );
}

/** What was before above, what is after below, on one grid. */
export function Flow({ drawing, onPick }: { drawing: Drawing; onPick: (id: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const sizes = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    sizes.observe(ref.current!);
    return () => sizes.disconnect();
  }, []);
  // Both sides are drawn alike, so that a step stands right under itself.
  // What the card has inside its borders and padding.
  const zoom = drawing.width ? Math.max(SMALLEST, Math.min(1, width / drawing.width)) : 1;
  const wide = width > 0 && drawing.width * zoom > width + 1;
  // A wide flow opens where the first change is.
  const scroll = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!wide) return;
    const changed = [drawing.before, drawing.after].flatMap((side) => side?.boxes ?? []).filter((box) => box.state !== "same");
    if (changed.length) scroll.current!.scrollLeft = Math.min(...changed.map((box) => box.x)) * zoom - width / 3;
  }, [drawing, wide]);
  const rows: [Side | null, string, string][] = [
    [drawing.before, t("histBefore"), "before"],
    [drawing.after, drawing.before ? t("histAfter") : t("histThisVersion"), "after"],
  ];
  return (
    <div className={"hsFlow" + (wide ? " wide" : "")} ref={ref}>
      <div className="hsScroll" ref={scroll} tabIndex={wide ? 0 : undefined}>
        {width > 0 && rows.map(([side, title, name]) => side && (
          <section key={name} className={name} aria-label={title} style={{ width: Math.max(width, drawing.width * zoom) }}>
            <h4>
              {title}
              <small>{fill(t("histSteps"), { count: side.steps })}</small>
            </h4>
            <Board side={side} drawing={drawing} zoom={zoom} gaps={name === "before" ? drawing.gaps : []} onPick={onPick} />
          </section>
        ))}
      </div>
      {wide && <p>{t("histFlowWide")}</p>}
    </div>
  );
}
