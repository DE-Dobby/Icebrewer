import { drop, read, write } from "./kept-in-browser.ts";

// Code which was typed and is not in its file yet. A draft holds the job alone,
// so this tab keeps the code itself: over the way to the connections and back,
// and over a reload.
export type Typed = { text: string; saved: string | null; sha: string | null };
const KEY = "typedCode";
const all = (): Record<string, Record<string, Typed>> => JSON.parse(read("sessionStorage", KEY) || "{}");
export const typedCode = (job: unknown) => all()[String((job as any)?.filename ?? job)] ?? {};
export function keepTyped(job: unknown, code: string, typed: Typed | null) {
  const held = all(), name = String((job as any)?.filename ?? job);
  const files = (held[name] ??= {});
  if (typed) files[code] = typed;
  else delete files[code];
  if (!Object.keys(files).length) delete held[name];
  if (Object.keys(held).length) write("sessionStorage", KEY, JSON.stringify(held));
  else drop("sessionStorage", KEY);
}
export const forgetTyped = (job: unknown) => Object.keys(typedCode(job)).forEach((code) => keepTyped(job, code, null));

// The code files a job names, beside its YAML file. The part which holds their
// text sets these, so that saving and running know of them without reading it.
export const codeFiles = {
  /** Files of new steps which the server has yet to name: nothing reads them. */
  naming: new Map<string, Promise<void>>(),
  /** What waits for those names: a save, a run or a preview. */
  named: () => Promise.all([...codeFiles.naming.values()]),
  /** The file of a new step has its name: what is held of it goes along. */
  moved: (_was: string, _now: string): void => {},
  /** Counts the changes of code, on the screen or in a file: rows which were
      read before one are not those of the job as it is. */
  version: 0,
  /** Whether the screen holds code which its file does not. */
  dirty: (): boolean => false,
  /** Whether the screen holds this file otherwise than it is on the disk. */
  unsaved: (_code: string): boolean => false,
  /** What the screen holds of a file. */
  typed: (_code: string): string => "",
  /** Keeps what the screen holds of a file, and answers how to take back what
      is typed after this. What was saved to the file meanwhile stays. */
  hold: (code: string): (() => void) => () => codeFiles.takeBack(code),
  /** Takes back what is typed of a file of which nothing was held, as when the
      step was opened before the part which holds the text was there. */
  takeBack: (_code: string): void => {},
  /** Lets go of what was typed, for a page which is left without saving. */
  discard: (): void => {},
  /**
   * Writes what is on the screen. With ``before`` a run, a file which was changed
   * outside is taken in as well. Answers why the job may not go on, or "".
   */
  write: async (_beforeRun: boolean): Promise<string> => "",
};

/** Closes a wide code screen, before something which is shown behind it. */
export const closeWide = () => document.querySelector<HTMLElement>(".sqlBig .codeBack")?.click();
