// The flow of a job as a drawing, with a line of text under each step.
import { useLayoutEffect, useRef, useState } from "react";
import { places, type Step } from "./flow-draw.ts";
import { Shape } from "./Shape.tsx";

export interface Node extends Step {
  name: string;
  note?: string;
  bad?: boolean;
  /** It did not run. */
  off?: boolean;
}

// A column is at least this wide, and the columns share what room there is.
const NARROW = 148, WIDEST = 300, HIGH = 92, ICON = 42;

export function FlowDraw({ nodes, label, href }: { nodes: Node[]; label: string; href?: (key: string) => string }) {
  const at = places(nodes);
  const columns = Math.max(0, ...nodes.map(n => at[n.key].column)) + 1;
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([entry]) => setRoom(entry.contentRect.width));
    watch.observe(box.current!);
    return () => watch.disconnect();
  }, []);
  const WIDE = Math.min(WIDEST, Math.max(NARROW, Math.floor(room / columns)));
  const x = (key: string) => at[key].column * WIDE + WIDE / 2;
  const y = (key: string) => at[key].row * HIGH + ICON / 2 + 4;
  const width = columns * WIDE;
  const height = (Math.max(0, ...nodes.map(n => at[n.key].row)) + 1) * HIGH;
  return (
    <div className="flowDraw" ref={box} tabIndex={0} role="group" aria-label={label}>
      <div style={{ width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          {nodes.flatMap(n =>
            n.inputs.filter(i => i in at).map(i => {
              const from = x(i) + 24, to = x(n.key) - 24, bend = (to - from) / 2;
              return (
                <path key={i + "-" + n.key} className={n.off ? "off" : undefined}
                  d={`M${from} ${y(i)}C${from + bend} ${y(i)} ${to - bend} ${y(n.key)} ${to} ${y(n.key)}`} />
              );
            }),
          )}
        </svg>
        <ul>
          {nodes.map(n => {
            const inside = (
              <>
                <Shape kind={n.kind} bad={n.bad} off={n.off} />
                <b>{n.name}</b>
                {n.note ? <small>{n.note}</small> : null}
              </>
            );
            return (
              <li key={n.key} data-step={n.key} data-bad={n.bad || undefined}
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
