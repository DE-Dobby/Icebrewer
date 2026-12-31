// What the server says about the change history (icebrewer/history_api.py).
export interface Status {
  available: boolean;
  mode: "auto" | "manual" | "off";
  ask: boolean;
  repository: "none" | "own" | "shared";
  branch: string | null;
  unrecorded: string[];
  pending: number;
  failure: Trouble | null;
  problem?: Trouble;
  refused: Record<string, string>;
  /** The line at which such a file was refused: {job: line}. */
  refused_lines: Record<string, number>;
  remote: string | null;
  /** A merge or a rebase of the repository is not finished. */
  merging: boolean;
  /** Job files which still have the marks of a merge: {file: job}. */
  marked: Record<string, string | null>;
  /** "main": this may be a copy of a repository which Icebrewer made. */
  offer: "main" | null;
  unfound: Record<string, Missed[]>;
  /** The number vN of the newest record of each job. Empty where the history is off. */
  versions: Record<string, number>;
  /** A merge, rebase or the like is in progress: saves are recorded after it. */
  held?: Trouble;
}
/** An import whose file may be left out of the records (history_imports.py). */
export interface Missed { file: string; line: number; name: string; why: "missing" | "dynamic" | "refused" | "compiled" | "unread" | "many" }
export interface Trouble { code: string; detail: string }
export interface Named { id: string; key: string; type: string; name: string | null }
export interface Line { op: "same" | "added" | "removed"; old: number | null; new: number | null; text: string }
export interface FileChange { path: string; status: "added" | "removed" | "changed"; added: number; removed: number; lines: Line[]; job?: string | null }
export interface Setting { setting: string; before: unknown; after: unknown; lines?: Line[] }
export interface Changed extends Named {
  before_id: string;
  before_name: string | null;
  renamed: boolean;
  settings: Setting[];
  code: string[];
}
export interface Difference {
  added: Named[];
  removed: Named[];
  changed: Changed[];
  job: Setting[];
  files: FileChange[];
  unreadable: boolean;
  counts: { added: number; removed: number; changed: number; lines_added: number; lines_removed: number };
}
export interface Compared extends Difference { before: string | null; after: string | null; unfound: Missed[] }
export interface Item {
  id: string;
  at: string;
  author: string;
  kind: string | null;
  title: string | null;
  first: boolean;
  /** vN, the place of this record among those of the job. None where the history is off. */
  version?: number;
  jobs: string[];
  counts: Difference["counts"];
  added: Named[];
  removed: Named[];
  changed: Changed[];
  job_settings: Setting[];
}
export interface Listing {
  records: Item[];
  total: number;
  unrecorded: boolean;
  /** Where a list from a linked record starts. */
  start?: number;
}
export interface Version {
  record: string;
  path: string;
  yaml: string;
  code: Record<string, string>;
  steps: Record<string, any> | null;
  ids: Record<string, string>;
}
export interface RestorePreview {
  record: string;
  changes: Record<string, Difference>;
  affected: { job: string; tables: string[]; restorable: boolean }[];
  /** The name each job's file gives it, by its id. */
  names?: Record<string, string>;
  shared_code: string[];
  /** Helper files of the restored jobs: written back or left, and who else uses them. */
  helpers: { path: string; restored: boolean; jobs: string[] }[];
  unfound: Record<string, Missed[]>;
  expect: string;
}
export interface Sent { id: string; at: string; author: string; kind: string | null; title: string | null; subject: string; jobs: string[] }
export interface Conflict { file: string; job: string | null; job_name?: string | null; title?: string | null; entry: string; base: string | null; ours: string | null; theirs: string | null }
export interface Preview {
  remote: string | null;
  checked: boolean;
  checked_at?: string | null;
  send: { head: string | null; records: Sent[]; files: string[] };
  receive: { head: string | null; records: Sent[]; files: FileChange[]; skipped: { path: string; reason: string }[] };
  conflicts: Conflict[];
  /** Where the address has records which are not here: its files, and those which keep a send from joining. */
  join?: { files: string[]; blocked: string[] };
  unrelated?: boolean;
}
export type Side = "ours" | "theirs";
/** One version of a step on the data of today (icebrewer/history_rows.py). */
export interface RowSide {
  state: "ok" | "none" | "deferred" | "error" | "memory" | "busy";
  why?: string;
  step?: string;
  file?: string;
  error?: string;
  whole?: boolean;
  total?: number | null;
  columns?: { name: string; type: string }[];
  rows?: (string | null)[][];
}
export interface Match {
  key: string[];
  counts: { added: number; removed: number; changed: number };
  rows: { mark: "added" | "removed" | "changed" | "same"; before: (string | null)[] | null; after: (string | null)[] | null }[];
}
export interface StepRows { before: RowSide; after: RowSide; match: Match | null }
export type Choices = Record<string, Record<string, Side>>;
