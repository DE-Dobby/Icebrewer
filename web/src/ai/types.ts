// What the server answers about a draft of the AI.
export interface Model { model: string; host: string; local: boolean; private?: boolean; unencrypted: boolean; name?: string }
export interface Source { kind: "file" | "table" | "database"; path?: string; table?: string; connection?: string }
export interface Listed { path?: string; table?: string; rows: number | null; columns: string[]; more_columns?: number }
export interface Sources {
  folder: string;
  files: Listed[];
  tables: Listed[];
  databases: string[];
  /** How many sources one request takes. */
  limit: number;
  connections: Model[];
  connection: string | null;
}
export interface Target {
  key: string;
  table: string;
  mode: string;
  new_table: boolean | null;
  rows: number | null;
  existing_rows: number | null;
  columns: { name: string; type: string }[];
  new_columns: string[];
  sample: (string | null)[][];
  nulls: Record<string, number>;
  totals: Record<string, string>;
  before_totals: Record<string, string> | null;
  checks: { rule: string; columns?: string[]; ok: boolean; new?: number }[];
  error?: string | null;
}
export interface Question {
  id: string;
  kind: "choice" | "text";
  /** The answer decides whether the numbers are right: it stands out. */
  important?: boolean;
  /** Nothing is preselected and Apply waits for the person. */
  must?: boolean;
  text: string;
  note: string | null;
  selected: string | null;
  value?: string;
  options: { id: string; label: string; action?: string }[];
}
export interface Pair { old: string; new: string; key: string; source: string; compared: number; equal: number; sample: [string, string | null, string | null, boolean][] }
export interface Evidence {
  kind: "rows" | "result" | "none";
  failed: { step: string | null; error: string; table: string | null };
  columns: { missing: string[]; new: string[] };
  pairs: Pair[];
  message: string | null;
}
export interface Draft {
  /** Why nothing was calculated, where that is known. */
  no_result?: string;
  /** It writes a table in a way which one key must not apply. */
  careful?: boolean;
  rerun?: boolean;
  name: string | null;
  steps: Record<string, any>;
  order: string[];
  changes: {
    added: string[];
    changed: string[];
    removed: { key: string; name: string; type: string }[];
    settings: Record<string, { setting: string; before: unknown; after: unknown }[]>;
  };
  yaml_before: string;
  yaml_after: string;
  nodes: Record<string, { state: "ok" | "check_failed" | "blocked" | "not_calculated" | "no_new_files" | "error"; rows?: number; before_rows?: number | null; error?: string }>;
  targets: Target[];
  step_diff: { key: string; columns: string[]; rows: (string | null)[][]; marks: string[]; before: number; after: number; removed: number | null; added: number | null } | null;
  questions: Question[];
  notes: string[];
  not_calculated?: "time" | "memory" | null;
  evidence: Evidence | null;
}
export interface Suggestion { warnings: string[]; n: number; title: string; about: string; full_title?: string; grouped: string | null; keys: string[]; kinds: string[]; draft: Draft }
export interface Action {
  kind: "ask" | "again" | "model" | "connect" | "open" | "source" | "data" | "focus" | "add" | "choice";
  label: string;
  text?: string;
  scope?: "job" | "step";
  send?: boolean;
  step?: string;
  source?: Source;
}
export interface Why {
  code: string;
  what: string;
  whose: string;
  whose_text: string;
  tries: { n: number; reason: string; answer?: string; mark?: number[] }[];
  actions: Action[];
  guide: string[];
}
export interface Past { time: string; request: string; model: string; state: string; reason: string }
export interface Answer {
  why?: Why;
  id?: string;
  state: string;
  mode?: string;
  step?: string;
  attempt?: number;
  attempts?: number;
  elapsed?: number;
  received?: number;
  message?: string;
  /** Another AI, or this one set up anew, may help. */
  connect?: boolean;
  reasons?: string[];
  sent?: string[];
  /** A column which is gone, and what can be done without the AI. */
  gone?: { step: string; column: string; options: { how: "use" | "drop"; column: string }[] };
  suggest_sources?: Source[];
  draft?: Draft;
  suggestions?: Suggestion[];
  model?: Model;
  error?: string;
}
