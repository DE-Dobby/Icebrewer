// What the canvas is given by the editor, and what it asks of it.
import type { Edge } from "../core/types.ts";
import type { CardStep, CardWords, Progress } from "./cards.ts";
import type { Mark } from "./marks.ts";
import type { LineageInfo } from "./lineage.ts";
import type { Band } from "./cards.ts";

export interface CanvasStep extends CardStep {
  x: number;
  y: number;
  record?: CardStep["record"] & { duration?: number; title?: string };
  /** Of a collect step. */
  tables?: string[];
}

export interface CanvasModel {
  /** The job has been read. Until then no step is known to be missing. */
  opened: boolean;
  steps: Record<string, CanvasStep>;
  edges: Edge[];
  states: Record<string, string | undefined>;
  selected: string | null;
  /** The chosen line. */
  line: number | null;
  /** The step of a run which the panel beside shows. */
  inspected: string | null;
  busy: boolean;
  /** A run started on this page. */
  localRun: boolean;
  live: { matched: boolean; steps: Record<string, Progress & { title?: string }>; starting?: boolean } | null;
  lineage: LineageInfo | null;
  words: CardWords;
  bandOf: (type: string) => Band;
  takesInput: (type: string) => boolean;
  written: (key: string) => boolean;
  unfinished: (key: string) => string;
  changed: (key: string) => boolean;
  marks: Record<string, Mark>;
  /** Changes when the old page would have drawn everything anew. The canvas then fits again. */
  drawn: string;
}

export interface CanvasActions {
  /** Choose a step and draw. */
  choose: (key: string) => void;
  /** While a run goes on: show a step of it. */
  inspect: (key: string) => void;
  /** Choose a line; null lets go of the chosen one. */
  chooseLine: (index: number | null) => void;
  /** Take a line away. */
  cut: (index: number) => void;
  /** Move a card under the pointer. No undo entry until it is let go. */
  move: (key: string, x: number, y?: number) => void;
  link: (from: string, to: string) => void;
  /** Draw again after a drag, a cancelled drag or an unfinished line. */
  redraw: () => void;
  /** The menu of the steps which may follow one. `at` is where the new one goes. */
  next: (key: string, x: number, y: number, opener: Element, at?: [number, number]) => void;
  /** The menu of the steps which may stand on a line. */
  between: (index: number, x: number, y: number, opener: Element) => void;
  /** Lay all steps out anew. */
  tidy: () => void;
  /** A step of the bar, pressed: it goes where the band's add button puts it. */
  addKind: (kind: string, button: HTMLElement) => void;
  /** A step of the bar, dragged onto the canvas: at a place, and into a line if it was let go on one. */
  drop: (kind: string, at: { x: number; y: number }, line: number | null) => void;
  /** Whether a step of this kind may stand on a line. */
  fits: (kind: string, line: number) => boolean;
  /** The short name of a kind of step. */
  kindName: (kind: string) => string;
  /** A band's add button. `left` is where the new step goes, `button` is focused again. */
  addInBand: (band: Band, left: () => number, button: HTMLElement) => void;
  /** The canvas moved under an open menu. */
  scrolled: (left: number, top: number) => void;
}
