// The dialogs for memory and a new connection are a part of their own, fetched
// when one is first asked for.
import { useEffect, useState, type ComponentProps } from "react";
import { readPlain, send } from "../api/client";
import type { Budget } from "../api/types";
import { read, write } from "../core/kept-in-browser";
import { partAsked, partOf } from "../core/part";
import type { AddConnection as Connection } from "../dialogs/connection/AddConnection";

export interface DialogsPart {
  AddConnection: typeof Connection;
  openMemory: (budget?: Budget) => void;
}

const part = partOf<DialogsPart>("editor-dialogs", "icebrewerDialogs");
export const openMemory = (budget?: Budget) => void partAsked(part).then(found => found.openMemory(budget), () => {});

/** At the start of the page, where nobody has chosen on this computer yet. */
export async function askMemory() {
  try {
    const budget = await readPlain<Budget>(await send("budget", {}));
    if (budget.error || budget.chosen || document.querySelector("dialog[open]")) return;
    const found = await part.load();
    // Where no choice can be kept, it is said once and not on every page.
    if (budget.unwritable) {
      if (read("sessionStorage", "memorySaid")) return;
      write("sessionStorage", "memorySaid", "1");
    }
    if (!document.querySelector("dialog[open]")) found.openMemory(budget);
  } catch {
    // The page says itself that the server is silent.
  }
}

export function AddConnection(props: ComponentProps<typeof Connection>) {
  const [, setCame] = useState(false);
  useEffect(() => {
    if (!part.here()) partAsked(part).then(() => setCame(true), props.onCancel);
  }, []);
  const found = part.here();
  return found ? <found.AddConnection {...props} /> : null;
}
