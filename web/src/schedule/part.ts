// The schedule screens are a part of their own, so that neither page grows by them.
import { partAsked, partOf } from "../core/part.ts";
import type { PanelProps } from "./Panel.tsx";
import type { Cell, Tab } from "./Tab.tsx";

export interface Schedule {
  Tab: typeof Tab;
  Cell: typeof Cell;
  panel: (host: Element, props: PanelProps) => void;
  drop: (host: Element) => void;
}

export const schedulePart = partOf<Schedule>("schedule", "icebrewerSchedule");
export const askSchedule = () => partAsked(schedulePart);
