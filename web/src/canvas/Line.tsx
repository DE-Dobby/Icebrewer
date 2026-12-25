import { memo } from "react";

export interface LineHandlers {
  choose: (index: number) => void;
  insert: (index: number, x: number, y: number, opener: Element) => void;
  busy: () => boolean;
}

interface Props {
  index: number;
  d: string;
  width: number;
  className: string;
  trace: string;
  button: boolean;
  on: boolean;
  x: number;
  y: number;
  label: string;
  handlers: LineHandlers;
}

export const Line = memo(function Line(p: Props) {
  return (
    <g className={"eg" + p.trace}>
      <path className={p.className} style={{ strokeWidth: p.width }} d={p.d} />
      <path className="hit" data-i={p.index} d={p.d} onClick={() => p.handlers.choose(p.index)} />
      {p.button && (
        <g
          className={`pl ${p.on ? "on" : ""}`}
          data-p={p.index}
          tabIndex={0}
          role="button"
          aria-haspopup="menu"
          aria-label={p.label}
          transform={`translate(${p.x} ${p.y})`}
          onClick={(v) => {
            if (!p.handlers.busy()) p.handlers.insert(p.index, v.clientX + 12, v.clientY - 20, v.currentTarget);
          }}
          onKeyDown={(e) => {
            if (p.handlers.busy() || !["Enter", " "].includes(e.key)) return;
            e.preventDefault();
            const box = e.currentTarget.getBoundingClientRect();
            p.handlers.insert(p.index, box.right + 8, box.top, e.currentTarget);
          }}
        >
          <circle r="10" />
          <path d="M-4 0H4M0-4V4" />
        </g>
      )}
    </g>
  );
});
