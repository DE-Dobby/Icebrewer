// What the work screen knows of the history also with it closed: whether saves
// wait to be recorded, as the user is in the middle of a merge or the like, and
// the number of the newest record of the job which is open.
import { post, ask } from "./api.ts";
import { state } from "../core/store.ts";
import type { Status } from "./types.ts";

let held = false;
let versions: Status["versions"] = {};
/** The names the history has for jobs which are opened by their file. */
const names: Record<string, string> = {};
const listeners = new Set<() => void>();
const changed = () => listeners.forEach((listener) => listener());
export const isHeld = () => held;
export const onHeld = (listener: () => void) => (listeners.add(listener), () => void listeners.delete(listener));

/** vN of the job which is open, or nothing where it has no record. */
export function versionNow(): number | undefined {
  const job: unknown = state.job;
  // A file which is not there yet has no record, whatever had its name before.
  if (job && typeof job === "object" && (job as { fresh?: boolean }).fresh) return;
  return versions[typeof job === "string" ? job : names[JSON.stringify(job)]];
}

export function noteStatus(status: Status) {
  held = !!status.held && status.mode === "auto";
  versions = status.versions ?? {};
  changed();
}

let asked = 0;

export async function lookHeld() {
  const turn = ++asked;
  try {
    const status = await ask<Status>("status");
    if (turn !== asked) return; // A later question has the newer answer.
    noteStatus(status);
    const job: unknown = state.job;
    if (typeof job === "string" || (job as { fresh?: boolean } | null)?.fresh || !Object.keys(versions).length) return;
    names[JSON.stringify(job)] = (await post<{ job: string }>("progress", { job })).job;
    changed();
  } catch {
    // The screen does without both.
  }
}
