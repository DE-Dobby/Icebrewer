// The small map: every step as a dot and the part which is on screen as a frame.
// Shown while part of the job is off the screen, and for a job of MANY steps
// also while all of it shows, where there is room beside the step bar. A press
// or a drag moves the view; the keyboard moves it with the arrows.
import { useEffect, useState, type KeyboardEvent, type PointerEvent } from "react";
import { t } from "../core/i18n.ts";
import { NH, NW, CY } from "./layout.ts";
import type { View } from "./view.ts";

const MANY = 12, WIDE = 150, HIGH = 76;

export function MiniMap({ view }: { view: View }) {
  const [, setTick] = useState(0);
  useEffect(() => {
    let frame = 0;
    const off = view.onPlace(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setTick((n) => n + 1));
    });
    return () => {
      off();
      cancelAnimationFrame(frame);
    };
  }, [view]);
  const el = view.elements, spots = view.spots;
  if (!el || !spots.length || !el.vw.clientWidth) return null;
  const x = Math.min(...spots.map((s) => s.x)), y = Math.min(...spots.map((s) => s.y));
  const X = Math.max(...spots.map((s) => s.x + NW)), Y = Math.max(...spots.map((s) => s.y + NH));
  const seen = { x: el.vw.scrollLeft / view.z, y: el.vw.scrollTop / view.z, w: el.vw.clientWidth / view.z, h: el.vw.clientHeight / view.z };
  const whole = x >= seen.x - 1 && y >= seen.y - 1 && X <= seen.x + seen.w + 1 && Y <= seen.y + seen.h + 1;
  // In the corner below the flow where the step bar leaves room, else above the bar.
  const dock = el.box.querySelector<HTMLElement>("#lbs")?.offsetWidth ?? 0;
  const beside = el.vw.clientWidth - dock >= 2 * (WIDE + 20);
  if (whole && !(beside && spots.length >= MANY)) return null;
  const left = Math.min(x, seen.x), top = Math.min(y, seen.y);
  const width = Math.max(X, seen.x + seen.w) - left, height = Math.max(Y, seen.y + seen.h) - top;
  const scale = Math.min(WIDE / width, HIGH / height);
  const go = (e: PointerEvent<SVGSVGElement>) => {
    if (!e.buttons) return;
    const r = e.currentTarget.getBoundingClientRect();
    view.autoFit = false;
    el.vw.scrollTo(
      (left + (e.clientX - r.left) / scale) * view.z - el.vw.clientWidth / 2,
      (top + (e.clientY - r.top) / scale) * view.z - el.vw.clientHeight / 2,
    );
  };
  const keys = (e: KeyboardEvent) => {
    const by = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[e.key];
    if (!by) return;
    e.preventDefault();
    view.autoFit = false;
    el.vw.scrollBy(by[0] * el.vw.clientWidth * 0.4, by[1] * el.vw.clientHeight * 0.4);
  };
  return (
    <svg
      id="minimap"
      style={{ bottom: beside ? 12 : 92 }}
      role="application"
      tabIndex={0}
      aria-label={t("smallMap")}
      width={width * scale}
      height={height * scale}
      viewBox={`${left} ${top} ${width} ${height}`}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        go(e);
      }}
      onPointerMove={go}
      onKeyDown={keys}
    >
      {spots.map((s, i) => <circle key={i} cx={s.x + NW / 2} cy={s.y + CY} r={26} />)}
      <rect x={seen.x} y={seen.y} width={seen.w} height={seen.h} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
