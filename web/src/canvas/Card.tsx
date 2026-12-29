import { memo, type KeyboardEvent, type PointerEvent } from "react";
import { t } from "../core/i18n.ts";
import type { CardView } from "./cards.ts";
import { Station } from "./Station.tsx";

export interface CardHandlers {
  onClick: (key: string) => void;
  onKeyDown: (key: string, e: KeyboardEvent<HTMLElement>) => void;
  onPointerDown: (key: string, e: PointerEvent<HTMLElement>) => void;
  onPointerMove: (e: PointerEvent<HTMLElement>) => void;
  onPointerUp: (e: PointerEvent<HTMLElement>) => void;
  onPointerCancel: (e: PointerEvent<HTMLElement>) => void;
}

interface Props extends Omit<CardView, "key" | "station"> {
  id: string;
  symbol: string;
  box: string;
  band: CardView["station"]["band"];
  drawing: CardView["station"]["style"];
  left: number;
  top: number;
  /** Lineage: the classes it adds and what it says. */
  trace: string;
  description?: string;
  handlers: CardHandlers;
}

// The name is left empty here: fitting it writes it (view.fitCardNames).
export const Card = memo(function Card(p: Props) {
  return (
    <div
      className={p.className + p.trace}
      data-k={p.id}
      data-full={p.full}
      data-warning={p.warning}
      data-phase={p.phase}
      title={p.title}
      tabIndex={0}
      role="button"
      aria-keyshortcuts={p.shortcut}
      aria-label={p.label}
      aria-description={p.description}
      style={{ left: p.left, top: p.top }}
      onClick={() => p.handlers.onClick(p.id)}
      onKeyDown={(e) => p.handlers.onKeyDown(p.id, e)}
      onPointerDown={(e) => p.handlers.onPointerDown(p.id, e)}
      onPointerMove={p.handlers.onPointerMove}
      onPointerUp={p.handlers.onPointerUp}
      onPointerCancel={p.handlers.onPointerCancel}
    >
      <Station band={p.band} symbol={p.symbol} box={p.box} style={p.drawing} />
      <span className="l">
        <b data-name={p.name} />
        <small>
          <span>
            <em>{p.kind}</em>
            {" " + p.detail}
          </span>
          <span className={p.unfinished ? "unfinished" : p.tone && "mark " + p.tone}>
            {p.status}
            {p.delta && <i className="delta">{(p.status ? " " : "") + p.delta}</i>}
          </span>
        </small>
      </span>
      {p.input && <i className="pt in" />}
      {p.output !== null && <i className={`pt out ${p.output}`} />}
      {p.raw != null && <span className="rawBadge">{"↓ " + p.raw}</span>}
      {p.changed && <span className="changed">{t("changedMark")}</span>}
    </div>
  );
});
