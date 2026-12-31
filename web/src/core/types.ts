// The editor's data. A step keeps the field names of the old page, so that the
// model which writes YAML and drafts stays the same word for word.
export type Kind =
  | "file" | "db" | "ice" | "split" | "embed" | "filt" | "cols" | "union"
  | "join" | "agg" | "dd" | "sql" | "py" | "chk" | "load" | "collect";

/** A number which JavaScript cannot hold, or text which is not one, as the server writes it. */
export type Literal = { number: string } | { invalidNumber: string } | { invalidQuote: string };

export interface Rule { kind: string; col: string; arg: string }

export interface Step {
  t: Kind;
  /** The name on the card. */
  n: string;
  /** The settings in the order of the schema: [label, value]. */
  c: [string, string][];
  x: number;
  y: number;
  /** Text of a card with nothing set. */
  s: string;
  rules: Rule[];
  defaultTitle?: boolean;
  suggestId?: boolean;
  insert?: { a: string; b: string; i: number; all?: boolean };
  /** Where a new step goes may still be chosen: "?" where it has to be, "any" among all lines. */
  placing?: "?" | "free" | "any";
  /** A join which lost a line: what stood on each side that is empty now. Kept in drafts, never in YAML. */
  vacant?: [string | null, string | null];
  pairs?: [string, string][];
  listKey?: boolean;
  mappedKey?: boolean;
  raw?: string;
  read?: any;
  types?: Record<string, string>;
  overwriteRaw?: boolean;
  autoRaw?: boolean;
  /** The way of loading which the editor chose for a new table. */
  fitted?: string;
  columns?: any;
  skip?: any;
  table_options?: Record<string, any>;
  pendingColumns?: any;
  byGroup?: boolean;
  /** What a Python step passes to the parameters of its function with a default. */
  settings?: Record<string, unknown>;
  /** The tables a collect step gives; none where it gives one, named after the step. */
  tables?: string[];
  /** The saved connections whose values a collect step's function receives. */
  conns?: string[];
  /** Seconds a Python step may run, where the job says. */
  timeLimit?: number;
  /** Rows being edited, unfinished ones included. Kept in drafts, never in YAML. */
  build?: any;
  take?: any;
  groupMap?: [string, any][];
  metricMap?: [string, any][];
  keep?: any;
  /** Of a load step: how its panel names the table. "new" is to be made by this job. */
  tableKind?: "existing" | "new";
  dateColumn?: string;
  /** Of a load in replace_from mode. */
  replaceColumn?: string;
  maxBack?: number | string;
  /** The column by which a database step reads only changed rows. */
  incremental?: string;
  overlap?: string | number;
  /** What a table does when its source gains a column: "stop" (the default) or "add". */
  newColumns?: string;
  autoTitle?: string;
  removeMissing?: any;
  unreadable?: string;
  search?: any;
  /** A check which tells and does not stop the load. */
  warnOnly?: boolean;
  parts?: any;
  // From a run or a preview. Cleared by every edit, never part of undo.
  record?: any;
  /** Sample rows and their column names. */
  v?: any[][];
  h?: string[];
  r?: any;
  error?: string;
  previousError?: string;
  /** Snapshots of a table and the current one. */
  sn?: any[];
  cur?: number;
  // What a kind of step adds for itself (the filter's sqlMode and opened).
  [more: string]: any;
}

/** A line. From a collect step with several outputs it says which table it takes. */
export type Edge = [from: string, to: string, output?: string];
export type Steps = Record<string, Step>;

export interface Graph { N: Steps; E: Edge[] }

export interface RunDate { days_ago: number; timezone: string; [more: string]: any }
