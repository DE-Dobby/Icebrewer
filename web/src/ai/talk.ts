// The turns of one job's talk: what the server kept, read into one shape, and
// what only this tab knows (the drafts it can show, what was applied or undone).
// The shapes of the server's answers (contract 3) are read here and nowhere else.
import type { Step } from "./place.ts";
import type { Draft, Why } from "./types.ts";

export type Kind = "change" | "answer" | "same" | "elsewhere" | "ask" | "error" | "cards";
export interface Receipt {
  changes?: string[];
  /** Sums are decimal texts, so that no digit is lost. */
  /** "added": a load which adds rows, so what is compared is what was added.
   * data_moved: the job as it is would no longer write what the table holds. */
  tables?: { compares?: "table" | "added"; data_moved?: boolean | null;
    /** The first and last day of the column the table is grouped or filtered by. */
    days?: { column: string; before: [string, string] | null; after: [string, string] | null }; name: string; new?: boolean; from?: string | null; rows?: [number | null, number | null]; sums?: { column: string; before: string | number | null; after: string | number | null }[] }[];
  guessed?: string[];
}
export interface Facts {
  run?: string; status?: string; at?: string; good?: { run: string; at: string } | null; job_changed?: boolean | null;
  version?: [number, number] | null;
  sources?: { step: string; rows?: [number | null, number | null] | null; columns_gone?: string[] | null; columns_new?: string[] | null; types?: [string, string, string][] | null }[];
  steps?: { step: string; rows?: [number | null, number | null] | null }[];
  stopped_at?: string | null; reason?: string | null;
}
export interface Reply {
  text?: string;
  facts?: Facts | null;
  /** The talk keeps no rows: they are worked out again when asked for. */
  table?: { columns: string[]; rows?: unknown[][]; more?: boolean; how?: string } | null;
  go?: "schedule" | "table" | "connections" | "code";
  /** Whether it is of the job, or of the draft which was open. */
  about?: "job" | "draft";
  /** The number of that draft. */
  number?: number;
  fill?: { schedule?: string; table?: string };
}
export interface Turn {
  key: string;
  /** The server's id of the answer: what "from" and Apply name. */
  id?: string;
  who: "me" | "ai" | "mark";
  text: string;
  at: number;
  kind?: Kind;
  base?: string | null;
  reply?: Reply;
  receipt?: Receipt;
  /** The number of a draft, as "초안 2". An answer which brings a repair has one. */
  n?: number;
  /** A column which is gone, and the ways about it, beside a repair. */
  gone?: { step: string; column: string; options: { how: "use" | "drop"; column: string }[]; chosen?: number };
  title?: string;
  applied?: boolean;
  /** Its place in the order of applies, with the job before and after it. */
  was?: Step;
  dropped?: boolean;
  /** Only this tab knows of it: the server keeps no such turn. */
  local?: boolean;
  /** Where a request ended without an answer: what the server said of it. */
  end?: { state: string; message?: string; why?: Why; gone?: any; suggest_sources?: any[]; connect?: boolean;
    readings?: { label: string; as?: "change" | "why"; elsewhere?: Reply; answer?: Reply }[] };
  /** The sentence which asked, and how, so that it can be asked again. */
  asked?: string;
  mode?: string;
  repair?: boolean;
}
/** A draft which this tab can show and, while the server has it, apply. */
export interface Held { draft: Draft; mode: string; why: Why | null; retried: string[] }

let made = 0;
export const newKey = () => Date.now().toString(36) + "-" + (made++).toString(36);

const object = (v: unknown): v is Record<string, any> => !!v && typeof v === "object" && !Array.isArray(v);

/** An answer of the AI: what it says stands under its kind, beside the draft's
 * own parts. */
export function replyOf(found: Record<string, any>): { kind?: Kind; reply?: Reply; receipt?: Receipt; base?: string | null; n?: number } {
  const kind = found.kind as Kind | undefined;
  const nested = object(found.answer) ? found.answer : object(found.elsewhere) ? found.elsewhere : found;
  const reply: Reply = {};
  for (const key of ["text", "facts", "table", "go", "fill", "about", "number"] as const) if (nested[key] != null) (reply as any)[key] = nested[key];
  const receipt = found.receipt ?? nested.receipt;
  return {
    kind, reply: Object.keys(reply).length ? reply : undefined, receipt: object(receipt) ? (receipt as Receipt) : undefined,
    base: found.base ?? null, n: typeof found.number === "number" ? found.number : undefined,
  };
}

/** The turns as the server keeps them: the person's and the answer's apart. */
export function fromServer(list: unknown): Turn[] {
  if (!Array.isArray(list)) return [];
  const found: Turn[] = [];
  for (const raw of list) {
    if (!object(raw)) continue;
    const at = Date.parse(raw.at) || 0, id = raw.id == null ? undefined : String(raw.id);
    const text = typeof raw.text === "string" ? raw.text : "";
    if (raw.who === "me") {
      // A card which was picked is kept without words.
      // Its id is its answer's with a "q": this tab's copy of it is known by it.
      if (text) found.push({ key: id ?? newKey(), id, who: "me", text, at });
      continue;
    }
    const content = object(raw.answer) ? raw.answer : {};
    // The answer's parts stand in "answer" itself here.
    const said = replyOf({ ...content, answer: undefined, elsewhere: undefined, kind: raw.kind, base: raw.base, number: raw.number });
    if (said.reply && typeof (content as any).number === "number") said.reply.number = (content as any).number;
    const turn: Turn = { key: id ?? newKey(), id, who: "ai", at, text: said.reply?.text ?? "", kind: said.kind, base: said.base, reply: said.reply, receipt: said.receipt, n: said.n, applied: !!raw.applied };
    if (raw.failed || !raw.kind) {
      turn.kind = "error";
      turn.end = { state: "failed", message: text };
    }
    if (turn.n != null) turn.title = said.receipt?.changes?.[0];
    const before = found[found.length - 1];
    if (before?.who === "me") turn.asked = before.text;
    found.push(turn);
  }
  return found;
}

/** Where the server gave no number. */
export const nextNumber = (turns: Turn[]) => turns.reduce((n, x) => Math.max(n, x.n ?? 0), 0) + 1;

/** The server's turns, with what only this tab knows laid over them: its marks,
 * the numbers it gave and the ways to ask again. */
export function merged(server: Turn[], local: Turn[]): Turn[] {
  const known = new Map(local.filter((x) => x.who === "ai" && x.id).map((x) => [x.id!, x]));
  const kept = new Set(server.map((x) => x.id));
  const out = server.map((turn) => {
    const mine = turn.who === "ai" && turn.id ? known.get(turn.id) : undefined;
    if (!mine) return turn;
    return { ...mine, ...turn, n: mine.n ?? turn.n, title: mine.title ?? turn.title, dropped: mine.dropped, was: mine.was, applied: mine.was ? mine.applied : mine.applied || turn.applied,
      kind: mine.end ? mine.kind : turn.kind ?? mine.kind, reply: mine.reply ?? turn.reply, gone: mine.gone, receipt: turn.receipt ?? mine.receipt, end: mine.end ?? turn.end, mode: mine.mode, asked: mine.asked ?? turn.asked, repair: mine.repair };
  });
  // What the server does not keep stands after what it followed in the talk:
  // the two clocks do not say which came first.
  let after: Turn | undefined;
  for (const mine of local) {
    const same = (x: Turn) => x === mine || (!!mine.id && x.who === mine.who && x.id === mine.id);
    if (mine.who !== "mark" && !(mine.local && !(mine.id && kept.has(mine.id)))) {
      after = out.find(same) ?? after;
      continue;
    }
    // Sent as the page was left, before it had an id: the server's is the one.
    const sent = mine.who === "me" && !mine.id && out.find((x) => x.who === "me" && x.text === mine.text && !local.some((y) => y.id === x.id) && Math.abs(x.at - mine.at) < 5000);
    if (sent) {
      after = sent;
      continue;
    }
    out.splice(after ? out.indexOf(after) + 1 : 0, 0, mine);
    after = mine;
  }
  return out;
}

/** "초안 2를", "초안 3을": the particle follows how the number is read. */
export const object_ko = (n: number) => ([0, 1, 3, 6, 7, 8].includes(n % 10) ? "을" : "를");
/** "1로", "3으로". */
export const toward_ko = (n: number) => ([0, 3, 6].includes(n % 10) ? "으로" : "로");

/** "every day 09:00" and the like, as the command line writes a timing. */
export function timingOfFill(text: string | undefined): Record<string, unknown> | null {
  if (!text) return null;
  const s = text.trim().toLowerCase();
  let m;
  if ((m = /^(?:every day|daily)\s+(\d{1,2}):(\d\d)$/.exec(s))) return { kind: "daily", time: m[1].padStart(2, "0") + ":" + m[2] };
  if ((m = /^(?:every )?weekdays?\s+(\d{1,2}):(\d\d)$/.exec(s))) return { kind: "weekdays", time: m[1].padStart(2, "0") + ":" + m[2], days: [1, 2, 3, 4, 5] };
  if ((m = /^every\s+(\d+)\s*([mh])$/.exec(s))) return { kind: "every", every: m[1], unit: m[2] };
  if ((m = /^cron\s+(.+)$/.exec(s))) return { kind: "cron", cron: m[1] };
  return null;
}

// ---- what this tab keeps: the talk and its drafts, per job ----

export interface Kept { turns: Turn[]; drafts: [string, Held][]; base: string | null; view: string | null; open: boolean; place?: { at: number; file: number } }

const room = (job: string) => "icebrewerTalk:" + job;

export function read(job: string): Kept | null {
  try {
    const found = JSON.parse(sessionStorage.getItem(room(job)) ?? "null");
    return found && Array.isArray(found.turns) ? found : null;
  } catch {
    return null;
  }
}

/** Where the tab's storage is full, the older drafts give way, then all. */
export function write(job: string, kept: Kept) {
  for (const drafts of [kept.drafts.slice(-6), kept.drafts.slice(-1), []]) {
    try {
      sessionStorage.setItem(room(job), JSON.stringify({ ...kept, turns: kept.turns.slice(-60), drafts }));
      return;
    } catch { /* the next, smaller one */ }
  }
}

/** The timing of a fill as the schedule holds one. */
export function timingOfWords(text: string | undefined): Record<string, string> | null {
  const f = timingOfFill(text) as Record<string, string> | null;
  return f ? { [f.kind]: f.kind === "every" ? f.every + f.unit : f.time ?? f.cron } : null;
}
