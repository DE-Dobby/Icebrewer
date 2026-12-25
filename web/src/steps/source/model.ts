/** The connections to choose from: none yet, the known ones, and the step's own even when they are unknown. */
export const connectionChoices = (known: string[], ...own: string[]) => [...new Set(["", ...known, ...own])];
