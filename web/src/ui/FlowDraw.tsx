// The flow of a job as a drawing, with a line of text under each step.
import { useLayoutEffect, useRef, useState } from "react";
import { line, places, type Step } from "./flow-draw.ts";
import { Shape } from "./Shape.tsx";
import "./flow-draw.css";

export interface Node extends Step {
  name: string;
  note?: string;
  bad?: boolean;
  /** A few words above the step: what to look at. */
  badge?: string;
  /** The step to look at, drawn as usual with a glow. */
  mark?: boolean;
  /** It did not run. */
  off?: boolean;
}

// A column is at least this wide, and the columns share what room there is.
const NARROW = 148, WIDEST = 300, HIGH = 92, ICON = 42;

// Room to the right of the last column for the bracket of tables saved together.
const BRACKET = 110;

export function FlowDraw({ nodes, label, href, together }: { nodes: Node[]; label: string; href?: (key: string) => string; together?: { keys: string[]; label: string } }) {
  const at = places(nodes);
  const columns = Math.max(0, ...nodes.map(n => at[n.key].column)) + 1;
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([entry]) => setRoom(entry.contentRect.width));
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  const WIDE = Math.min(WIDEST, Math.max(NARROW, Math.floor((room - (together ? BRACKET : 0)) / columns)));
  const x = (key: string) => at[key].column * WIDE + WIDE / 2;
  const y = (key: string) => at[key].row * HIGH + ICON / 2 + 4;
  const width = columns * WIDE + (together ? BRACKET : 0);
  const tied = together?.keys.filter(k => k in at) ?? [];
  const height = (Math.max(0, ...nodes.map(n => at[n.key].row)) + 1) * HIGH;
  return (
    <div className="flowDraw" ref={box} tabIndex={0} role="group" aria-label={label}>
      <div style={{ width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          {nodes.flatMap(n =>
            n.inputs.filter(i => i in at).map(i => (
              <path key={i + "-" + n.key} className={n.off ? "off" : undefined} d={line(at, i, n.key, WIDE, HIGH, ICON / 2 + 4)} />
            )),
          )}
          {tied.length > 1 ? (() => {
            const left = Math.max(...tied.map(x)) + 56, ys = tied.map(y), from = Math.min(...ys) - 6, to = Math.max(...ys) + 24;
            return (
              <g className="colSaved">
                <path d={`M${left} ${from}h8q6 0 6 6V${to - 6}q0 6 -6 6h-8`} />
                <rect x={left + 24} y={(from + to) / 2 - 12} width={72} height={24} rx={12} />
                <text x={left + 60} y={(from + to) / 2 + 4}>{together!.label}</text>
              </g>
            );
          })() : null}
        </svg>
        <ul>
          {nodes.map(n => {
            const inside = (
              <>
                {n.badge ? <em>{n.badge}</em> : null}
                <Shape kind={n.kind} bad={n.bad} off={n.off} />
                <b>{n.name}</b>
                {n.note ? <small>{n.note}</small> : null}
              </>
            );
            return (
              <li key={n.key} data-step={n.key} data-bad={n.bad || undefined} data-mark={n.mark || undefined}
                style={{ left: x(n.key) - WIDE / 2 + 2, top: at[n.key].row * HIGH + 4, width: WIDE - 4 }} title={n.name}>
                {href ? <a href={href(n.key)}>{inside}</a> : inside}
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
