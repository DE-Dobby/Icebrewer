// The server's replies, by action. The server builds them by hand (server.py);
// only what a React page reads is listed.

export type RunStatus = "success" | "failed" | "partial" | "running" | "interrupted" | "waiting";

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
  run_id: string;
  status: RunStatus;
  started: string;
  duration?: number | null;
  /** A date, in a Log and in history. */
  run_date?: string | null;
  steps?: Record<string, ProgressStep>;
  current?: string;
  completed?: number | null;
  total?: number | null;
  tables_total?: number;
  tables_loaded?: number;
  needs_reconciliation?: string[];
}

export interface ProgressStep {
  status?: string;
  title?: string;
  raw?: string;
  raw_status?: string;
}

export interface Target {
  table: string;
  rows?: number | null;
  added?: number | string | null;
  updated?: number | string | null;
  deleted?: number | string | null;
  run_id?: string;
  started?: string;
}

export interface HistoryMark {
  run_id: string;
  status: RunStatus;
  started: string;
  duration?: number | null;
  run_date?: string | null;
}

/** A job which is registered, or one project file of "files". */
export interface JobRow {
  id: string;
  name?: string | number | null;
  file?: string | null;
  changed?: boolean;
  revision?: string;
  next?: string[];
  run_date?: RunDateRule | null;
  waiting?: boolean;
  last?: LastRun | null;
  history?: HistoryMark[];
  targets?: Target[];
  draft?: { saved_at: string } | null;
  failure_reason?: string | null;
  draft_only?: false;
}

/** A draft of a file which was never saved. */
export interface DraftRow {
  draft_only: true;
  id: string;
  path?: string | null;
  name?: string | null;
  saved_at: string;
  tables?: string[];
}

export type ListRow = JobRow | DraftRow;

export interface JobsReply {
  error?: string;
  jobs: ListRow[];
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
}

export interface SuggestReply {
  error?: string;
  filename: string;
}

export interface RegisterReply {
  error?: string;
  job: string;
  revision: string;
}

export interface ExampleReply {
  error?: string;
  file: string;
}

export type ConnectionKind = "postgres" | "mysql" | "s3" | "catalog" | "ai";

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
  confirm?: string[];
}

export interface ParallelReply {
  error?: string;
  default: number;
  saved: "auto" | number;
  revision: string;
}

export interface MemoryReply {
  error?: string;
  revision: string;
  saved: string;
  saved_bytes: number;
  total_bytes: number;
  limit_bytes: number;
  source?: "cli" | "env" | null;
}
