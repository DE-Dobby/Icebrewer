// The dialogs and the rarer actions of the jobs page are a part of their own,
// fetched when one is first needed: the page itself stays small. It shares the page's React, words,
// requests and ranges, so that there is one of each.
import { readPlain, send } from "../api/client.ts";
import { can } from "../core/can.ts";
import type { Budget } from "../api/types.ts";
import { partAsked, partOf } from "../core/part.ts";
import type * as ranges from "../ui/range.ts";
import type * as actions from "./actions.ts";
import type { repeatsAgreed as agreed } from "../ui/start.ts";
import type { openNotices } from "./NoticesDialog.tsx";

export interface More extends Pick<typeof actions, "runAll" | "resume" | "askDate" | "makeExample" | "suggest" | "openWhenSuggested"> {
  repeatsAgreed: typeof agreed;
  openNotices: typeof openNotices;
  openMemory: (budget?: Budget) => void;
  /** Start a range of dates, or show the one of a job. */
  startRange: typeof ranges.start;
  lookRange: typeof ranges.look;
}

const part = partOf<More>("jobs-more", "icebrewerMore");

/** ``quiet`` where nothing was pressed, so that nothing is said of the wait. */
export const more = (quiet = false) => (quiet ? part.load() : partAsked(part));

/** At the start of the page, where nobody has chosen on this computer yet. */
export async function askMemory() {
  // Who may not keep a choice is not asked for one.
  if (!can("budget", { choice: "light" })) return;
  try {
    const budget = await readPlain<Budget>(await send("budget", {}));
    if (budget.error || budget.chosen || document.querySelector("dialog[open]")) return;
    const found = await more(true);
    if (!document.querySelector("dialog[open]")) found.openMemory(budget);
  } catch {
    // The page says itself that the server is silent.
  }
}
