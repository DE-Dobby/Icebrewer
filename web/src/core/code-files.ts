// The code files a job names, beside its YAML file. The part which holds their
// text sets these, so that saving and running know of them without reading it.
export const codeFiles = {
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
