// The calls of the pages about the schedule (icebrewer/schedule_api.py).
import { readData, send } from "../api/client";
import { has } from "../core/can";

export type Said = { code: string; text: string };
export type Refusal = Said & { job?: string; name?: string; table?: string; cures?: string[] };
/** Why a schedule does not run at its times, as the server says it. */
export type Halt = { kind: "paused" | "held" | "off" | "silent" | "broken"; code?: string; text?: string; resume?: string };
export type Entry = {
  halt?: Halt | null;
  key: string; name: string; timing: string; next: string; state: "waiting" | "running" | "paused" | "left_out" | "off";
  pending: number; running_since?: string | null; next_times: string[]; tables: string[]; jobs: string[];
  left_out: (Said & { job: string })[];
  /** Jobs of the entry which do not run now. */
  not_running?: string[];
  /** A time which passed with no run since, and why where that is known. */
  overdue?: { due: string; reason: "off" | "unstarted" | "asleep" | "waiting" | null; jobs: string[]; zone?: string | null };
  last: null | { by?: string; resumed?: boolean; status?: string; at: string; started?: string; finished?: string; duration?: number; error?: string | null; failed?: { step: string; error: string }[]; round?: number; label?: string | null };
  at_round?: { round?: number; label?: string | null }; failures?: number;
};
export type List = {
  on: boolean; manual: boolean; switched: boolean; file: "ok" | "none" | "broken"; timezone: string | null; tick: string | null;
  entries: Entry[]; paused: Record<string, Said & { since: string; reason?: string | null }>; missed: (Said & { job: string; dates: string[] })[];
  warnings: (Said & { time?: string; was?: string })[];
  runs_on?: "here" | "airflow"; waiting?: boolean; airflow?: { entries: Record<string, "current" | "old" | "none">; removed: string[] };
  care: { on: boolean; timing: string | null; keep_days: number | null }; revision: string; registered: string[]; log: string;
};
export type Timing = { every: string } | { daily: string } | { weekdays: string } | { cron: string };
export type Job = {
  halt?: Halt | null;
  job: string; registered: boolean; timezone: string | null; entry: Timing | null; next_times: string[];
  runs?: Run[];
  switched: boolean; runs_on?: "here" | "airflow"; care: boolean; care_timing?: string | null; refused: Refusal[]; notes: Said[]; revision: string; often?: boolean; problem?: string; broken?: string;
};
export type Shown = {
  kind: string; path: string | null; text: string; env_file: string | null; command: string; by_hand: boolean;
  shown: string; warnings: string[]; switched: boolean;
};
export type Run = { started: string; status: string; duration: number; error?: string | null };
export type Dag = { text: string; filename: string; fingerprint?: string; empty?: boolean; left_out: (Said & { job: string })[]; paused?: string[] };

/** A schedule is a run: adding, changing and removing one needs the right to
 * edit jobs and the right to run them, and with table care that of tables. */
export const mayChange = () => has("jobs.edit") && has("jobs.run");

export class Failed extends Error {
  conflict: boolean;
  constructor(message: string, conflict: boolean) {
    super(message);
    this.conflict = conflict;
  }
}

export async function call<T>(action: string, body: object = {}): Promise<T> {
  const data = await readData<T & { error?: string; conflict?: boolean }>(await send("schedule_" + action, body));
  if (data.error) throw new Failed(data.error, !!data.conflict);
  return data;
}
