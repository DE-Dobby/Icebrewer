// What of an AI answer this person is offered: never more than they may do by hand.
import { can, has } from "../core/can.ts";
import type { Action, Draft } from "./types.ts";

/** Whether one press applies a repair and runs the job. */
export const runsToo = (draft: Pick<Draft, "rerun">) => !!draft.rerun && can("run");

/** A button which answers why a request did not work. */
export const offered = (a: Pick<Action, "kind" | "step">) =>
  a.kind === "model" || a.kind === "connect" ? has("connections.manage") : a.kind !== "add" || a.step !== "py" || has("python.write");

/** Whether Apply may run the job as well: never where a part of the change is a
 * guess. */
export const guessed = (draft: Pick<Draft, "evidence">, names: string[] | undefined) => !!names?.length || draft.evidence?.kind === "none";
