import { memo, type KeyboardEvent, type MouseEvent, type PointerEvent } from "react";
import { t } from "../core/i18n.ts";

export interface LineHandlers {
  choose: (index: number, e: MouseEvent) => void;
  over: (index: number | null, e?: PointerEvent) => void;
  insert: (index: number, x: number, y: number, opener: Element) => void;
  cut: (index: number) => void;
  /** Go to the choice of the table which this line takes. */
  take: (index: number) => void;
  busy: () => boolean;
}

interface Props {
  index: number;
  d: string;
  width: number;
  className: string;
  trace: string;
  handlers: LineHandlers;
}

export const Line = memo(function Line(p: Props) {
  return (
    <g className={"eg" + p.trace}>
      <path className={p.className} style={{ strokeWidth: p.width }} d={p.d} />
      <path
        className="hit"
        data-i={p.index}
        d={p.d}
        onClick={(e) => p.handlers.choose(p.index, e)}
        onPointerMove={(e) => p.handlers.over(p.index, e)}
        onPointerLeave={() => p.handlers.over(null)}
      />
    </g>
  );
});

interface ToolProps {
  index: number;
  /** Only a table follows a check, so nothing can be put on that line. */
  add: boolean;
  /** Chosen, or under the pointer. */
  on: boolean;
  over: boolean;
  /** Where the buttons stand, on the line. */
  x: number;
  y: number;
  label: string;
  cutLabel: string;
  handlers: LineHandlers;
}

/** The buttons on a line. They are drawn after all lines, so that no line covers them. */
export const LineTools = memo(function LineTools(p: ToolProps) {
  const { handlers } = p;
  const pressed = (act: (e: KeyboardEvent<SVGGElement>) => void) => (e: KeyboardEvent<SVGGElement>) => {
    if (handlers.busy() || !["Enter", " "].includes(e.key)) return;
    e.preventDefault();
    act(e);
  };
  const shared = (at: number) => ({
    "data-p": p.index,
    role: "button",
    transform: `translate(${p.x + at} ${p.y})`,
  });
  return (
    <g className={`tools ${p.over ? "over" : ""}`} onPointerEnter={() => handlers.over(p.index)} onPointerLeave={() => handlers.over(null)}>
      {p.add && (
        <g
          {...shared(-11)}
          className={`pl ${p.on ? "on" : ""}`}
          tabIndex={0}
          aria-haspopup="menu"
          aria-label={p.label}
          onClick={(v) => {
            if (!handlers.busy()) handlers.insert(p.index, v.clientX + 12, v.clientY - 20, v.currentTarget);
          }}
          onKeyDown={pressed((e) => {
            const box = e.currentTarget.getBoundingClientRect();
            handlers.insert(p.index, box.right + 8, box.top, e.currentTarget);
          })}
        >
          <title>{t("lineAdd")}</title>
          <circle r="10" />
          <path d="M-4 0H4M0-4V4" />
        </g>
      )}
      {/* Beside the middle also without a plus: a press there chooses the line. */}
      <g
        {...shared(12)}
        className={`px ${p.on ? "on" : ""}`}
        tabIndex={0}
        aria-label={p.cutLabel}
        onClick={() => !handlers.busy() && handlers.cut(p.index)}
        onKeyDown={pressed(() => handlers.cut(p.index))}
      >
        <title>{t("disconnect")}</title>
        <circle r="10" />
        <path d="M-3.5-3.5L3.5 3.5M3.5-3.5L-3.5 3.5" />
      </g>
    </g>
  );
});

/** Which table of a step with several this line takes, or that none is chosen yet. */
export const LineTable = memo(function LineTable(p: { index: number; x: number; y: number; table: string; handlers: LineHandlers }) {
  const text = p.table || t("colChooseShort");
  const width = Math.max(48, [...text].reduce((sum, c) => sum + (c.charCodeAt(0) > 0x2e80 ? 12 : 7), 16));
  return (
    <g
      className={"tools takes" + (p.table ? "" : " none")}
      data-p={p.index}
      role="button"
      tabIndex={0}
      aria-label={p.table ? t("colTakes") + ": " + p.table : text}
      transform={`translate(${p.x} ${p.y})`}
      onClick={() => !p.handlers.busy() && p.handlers.take(p.index)}
      onKeyDown={(e) => {
        if (p.handlers.busy() || !["Enter", " "].includes(e.key)) return;
        e.preventDefault();
        p.handlers.take(p.index);
      }}
    >
      <rect x={-width / 2} y={-10} width={width} height={20} rx={10} />
      <text textAnchor="middle" dominantBaseline="central">{text}</text>
    </g>
  );
});
