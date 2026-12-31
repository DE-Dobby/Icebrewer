// The server's replies, by action. The server builds them by hand (server.py);
// only what a React page reads is listed.

export type RunStatus = "success" | "failed" | "partial" | "running" | "interrupted" | "waiting" | "not_run" | "held";

/** The rule of a dated job, as a row of the list carries it. */
export interface RunDateRule {
  days_ago?: number;
  timezone?: string;
  modes?: string[];
  file: string;
}

/** What a date of a job loaded last, from "revision". */
export interface PreviousRun {
  status: string;
  at: string;
}

export interface LastRun {
  /** It wrote no table because there was nothing to write. */
  nothing_new?: boolean;
  /** Somebody pressed Stop; the tables which it had loaded before. */
  stopped?: boolean;
  stopped_loaded?: string[];
  /** Of "held": what made the run stop before anything was loaded. */
  held?: { table: string; step: string; rows: [number, number]; usual: number; rule: string };
  /** Whether this run can be resumed. */
  resume?: { available: boolean; reason?: string | null };
  run_id: string;
  status: RunStatus;
  started: string;
  duration?: number | null;
  /** A date, in a Log and in history. */
  run_date?: string | null;
  /** Of "not_run": the failed job which held this one back, or with ``held``
   * the one whose held run it waits for. */
  blocked_by?: { job: string; name: string; held?: boolean };
  steps?: Record<string, ProgressStep>;
  current?: string;
  completed?: number | null;
  total?: number | null;
  tables_total?: number;
  tables_loaded?: number;
  needs_reconciliation?: string[];
  /** Of a run which waits to be tried again. */
  retry?: { attempt: number; times: number; at: string } | null;
}

export interface ProgressStep {
  status?: string;
  title?: string;
  raw?: string;
  raw_status?: string;
}

export interface Target {
  replaced?: { again: number; new: number; removed: number } | null;
  table: string;
  rows?: number | null;
  added?: number | string | null;
  updated?: number | string | null;
  deleted?: number | string | null;
  run_id?: string;
  started?: string;
  /** It lacks rows since an answer left them out, until it is built anew. */
  gap?: import("../steps/collect/gap.ts").Gap;
}

export interface HistoryMark {
  run_id: string;
  status: RunStatus;
  started: string;
  duration?: number | null;
  run_date?: string | null;
  /** A person stopped it: nothing failed. */
  stopped?: boolean;
}

/** A job which is registered, or one project file of "files". */
export interface JobRow {
  id: string;
  name?: string | number | null;
  file?: string | null;
  changed?: boolean;
  revision?: string;
  /** vN: the place of its newest record in its change history. */
  version?: number;
  /** The kinds of its steps in their order. */
  flow?: string[];
  next?: string[];
  run_date?: RunDateRule | null;
  last?: LastRun | null;
  history?: HistoryMark[];
  targets?: Target[];
  draft?: { saved_at: string; by?: DraftBy } | null;
  failure_reason?: string | null;
  /** The range of dates which the server runs or last ran for this job. */
  range?: { first: string; last: string; status: string } | null;
  draft_only?: false;
  /** The jobs which this one follows. */
  after?: string[];
}

/** The newest run of all jobs which ended before every job had its turn. */
export interface Cut {
  run_id: string;
  started: string;
  /** A job of it which has a record there. */
  job: string | null;
  total: number;
  ok: number;
  left: number;
  failed: number;
  stopped: number;
  held?: number;
  /** Neither done nor run by a resume. */
  apart: number;
  /** The jobs which never started, with their last success. */
  never: Record<string, string | null>;
}

/** A draft of a file which was never saved. */
export interface DraftRow {
  draft_only: true;
  id: string;
  path?: string | null;
  name?: string | null;
  saved_at: string;
  tables?: string[];
  by?: DraftBy;
}

/** Whose a draft is, where somebody signed in wrote it. */
export interface DraftBy { name: string; other: boolean }

export type ListRow = JobRow | DraftRow;

/** A job in the line of this computer. The server writes its words. */
export interface LineEntry {
  id: string;
  /** Its ID where it is of this project. */
  job: string | null;
  name: string;
  scheduled: boolean;
  /** It is only being registered: its steps are calculated and nothing is loaded. */
  checks?: boolean;
  /** Of a job which runs: the time left and the part done, where an earlier run tells. */
  left?: string | null;
  done?: number | null;
  stoppable?: boolean;
  /** A Stop was asked for and is being obeyed. */
  stopping?: boolean;
  /** One of a run of all jobs: a Stop ends the whole run. */
  night?: boolean;
  /** Of a job which waits. */
  place?: number;
  where?: string;
  why?: string;
}
export interface Line {
  running: LineEntry[];
  waiting: LineEntry[];
  /** How many jobs may run at a time. */
  jobs: number;
  /** Said where a place is free and the first job still does not fit. */
  room: string | null;
  error?: string;
}

/** What all jobs of this computer share. */
export interface Budget {
  error?: string;
  choice: "light" | "normal" | "much" | "custom";
  chosen: boolean;
  memory: number;
  at_once: number;
  total: number;
  contained: boolean;
  presets: Record<"light" | "normal" | "much", { memory: number; jobs: number }>;
  largest?: { job: string; bytes: number } | null;
  job_limit?: number;
  job_limit_source?: "saved" | "cli" | "env";
  /** What memory.txt holds is no size, or more than this computer has. */
  job_limit_unusable?: boolean;
  job_limit_revision?: string;
  /** The folder where the choice would be kept, where it cannot be written. */
  unwritable?: string | null;
}

/** How a run ended which the jobs page has started. */
export interface Ended {
  error?: string;
  cancelled?: boolean;
  /** It failed before any table of the run was loaded. */
  unloaded?: boolean;
  skip_notes?: string[];
}

export interface JobsReply {
  cut?: Cut | null;
  /** A run of all jobs goes on, whoever began it. */
  all_going?: boolean;
  error?: string;
  jobs: ListRow[];
  line?: Line;
  ended?: Record<string, Ended>;
  draft_ignored?: string[];
  draft_aside?: string[];
  /** Of "start": the jobs after it which were left out. */
  skip_notes?: string[];
}

export interface FileInfo extends JobRow {
  job: string;
  update?: string | null;
  applied?: string;
}

export interface FilesReply {
  error?: string;
  files: string[];
  fileInfo: Record<string, FileInfo>;
  total: number;
}

export interface AppendRisk {
  error?: string;
  repeated_appends: string[];
  repeated_files: Record<string, string[]>;
  input_revision: string;
  /** Tables which this run would replace otherwise than their last load did. */
  replaces?: string[];
}

export interface SuggestReply {
  error?: string;
  filename: string;
}

export interface ExampleReply {
  error?: string;
  file: string;
}

export type ConnectionKind = "postgres" | "mysql" | "s3" | "catalog" | "ai" | "api";

export interface Connection {
  name: string;
  kind: ConnectionKind;
  origin: "saved" | "env" | "aws" | "profile" | "local";
  protected?: boolean;
  host?: string;
  port?: number | string;
  user?: string;
  database?: string;
  bucket?: string;
  region?: string;
  endpoint?: string;
  warehouse?: string;
  tls?: boolean;
  /** The jobs which read through it: registered ones and files which are not. */
  uses?: { jobs?: string[]; files?: string[]; jobCount?: number; fileCount?: number };
}

export interface ConnectionsReply {
  error?: string;
  items: Connection[];
  catalog: string;
  override?: string | null;
  revision?: string;
  /** A connection test which did not get through. */
  failure?: string;
  /** Of "remove": the jobs which use the connection. */
  /** The jobs which use a connection, or their number for who may not see jobs. */
  confirm?: string[] | number;
}

export interface ParallelReply {
  error?: string;
  default: number;
  saved: "auto" | number;
  revision: string;
}

