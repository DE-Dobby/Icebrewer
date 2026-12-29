// How the parts of the editor join it. See core/README.md.
import type { ComponentType } from "react";
import { checkDefs, frameCheck } from "../core/checks";
import { unfinished } from "../core/steps";
import type { Kind, Step } from "../core/types";

export interface PanelProps { step: string; n: Step }

/** A required or checked setting, shown by the step frame. `at` is a selector inside #ins. */
export interface Field {
  at: string; label: string; empty: boolean;
  message?: string; also?: string[]; optional?: boolean; head?: string; tag?: string; number?: boolean;
  /** A second box which the step requires, marked with this one. */
  mark?: string;
  /** Required, but the mark is shown on another box. */
  unmarked?: boolean;
}

export interface StepDef {
  /** The settings, drawn after the frame's own fields. Keyed by the step: a new step gets a new one. */
  Panel: ComponentType<PanelProps>;
  /** An unfinished row or a value to fix. */
  problem?: (key: string, n: Step) => { selector: string; message: string } | undefined;
  /** What Finish step has to wait for, if anything. False keeps the panel open. */
  ready?: (n: Step) => Promise<boolean> | undefined;
  /** Called by Finish step before the panel closes: keeps what the panel proposes. */
  finish?: (key: string, n: Step) => void;
  /** Whether Finish step would keep something which no edit has made yet. */
  proposes?: (n: Step) => boolean;
  /** Replaces the frame's usual list of required settings. */
  fields?: (key: string, n: Step) => Field[];
}

export const stepDefs: Partial<Record<Kind, StepDef>> = {};
export const registerStep = (kind: Kind, def: StepDef) => void (stepDefs[kind] = checkDefs[kind] = def);
unfinished.check = (key) => frameCheck(key).count > 0;

/**
 * The places of the page which another part draws:
 *  canvas  inside .vb: #overview's siblings #vw, #lbs, .zm and #emptySteps
 *  studio  the icon view: #overview and what goes with it, and aside#live
 *  dialogs dialogs of the panels
 */
export type Place = "canvas" | "studio" | "dialogs" | "switchView";
export const places: Partial<Record<Place, ComponentType>> = {};
/** The load step's Try search tab, shown when an embedding step leads to it. */
export const searchTab: { Panel?: ComponentType<PanelProps> } = {};

/** Called where the old page called the panels' parts after a run. */
export const runParts: {
  /** After a run or preview answer is drawn and it stopped. */
  stopped?: (answer: any) => void;
  /** The failed card's button; false when there is nothing to mend. */
  tableRepair?: (key: string) => boolean;
  checkReveal?: (key: string, check: { rule: string; columns?: string[] }) => void;
} = {};

export const registerPlace = (place: Place, component: ComponentType) => void (places[place] = component);
