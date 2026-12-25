import type { Choice, Outline } from "./model";

export type ViewProps<K extends Outline["kind"]> = {
  outline: Extract<Outline, { kind: K }>;
  choice: Choice | null;
  /** Keeps the choice and reads the text of it again. */
  change: (choice: Choice | null) => void;
  /** Goes up when the choice was cleared by "Clear the choice". */
  cleared: number;
  num: (n: number) => string;
};
