// The dialogs of the jobs page are a part of their own, fetched when one is
// first needed: the page itself stays small. It shares the page's React, words,
// requests and ranges, so that there is one of each.
import { readPlain, send } from "../api/client.ts";
import type { Budget } from "../api/types.ts";
import { partAsked, partOf } from "../core/part.ts";
import type * as ranges from "../ui/range.ts";
import type { rdAsk as ask } from "../ui/RunDateDialog.tsx";

export interface More {
  rdAsk: typeof ask;
  openMemory: (budget?: Budget) => void;
  /** Start a range of dates, or show the one of a job. */
  startRange: typeof ranges.start;
  lookRange: typeof ranges.look;
}

const part = partOf<More>("jobs-more", "icebrewerMore");

/** ``quiet`` where nothing was pressed, so that nothing is said of the wait. */
export const more = (quiet = false) => (quiet ? part.load() : partAsked(part));

export const rdAsk: typeof ask = async question => (await more()).rdAsk(question);

/** At the start of the page, where nobody has chosen on this computer yet. */
export async function askMemory() {
  try {
    const budget = await readPlain<Budget>(await send("budget", {}));
    if (budget.error || budget.chosen || document.querySelector("dialog[open]")) return;
    const found = await more(true);
    if (!document.querySelector("dialog[open]")) found.openMemory(budget);
  } catch {
    // The page says itself that the server is silent.
  }
}
