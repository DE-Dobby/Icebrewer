// The rows of the jobs list and the words in them.
import { took } from "../core/took.ts";
import type { Cut, DraftRow, FileInfo, FilesReply, HistoryMark, LastRun, Line, LineEntry, ListRow, RunStatus, Target } from "../api/types.ts";
import type { List } from "../schedule/api.ts";
import { num } from "../core/values.ts";
import { lang, t } from "../core/i18n.ts";

export type State = RunStatus | "notrun" | "notsaved" | "differs"
  /** Stopped by a person, a time of the schedule which passed, a job which a
   * run of all jobs did not come to, and a schedule which stopped by itself. */
  | "stopped" | "overdue" | "left" | "halted";
/** "line": a job of another project, or a second run which waits. */
export type Kind = "draft" | "job" | "file" | "update" | "line";
export type Section = "running" | "waiting" | "rest";

export interface Model {
  key: string;
  kind: Kind;
  id: string;
  name: string;
  file: string;
  state: State;
  targets: Target[];
  history: HistoryMark[];
  last?: LastRun | null;
  flow?: string[];
  /** The row of the list or of the project files which the model is made from. */
  job?: Partial<FileInfo>;
  info?: FileInfo;
  draft?: { saved_at: string; path?: string | null } | DraftRow | null;
  revision?: string;
  href: string | null;
  twin?: boolean;
  /** Its place among the jobs of this computer. */
  entry?: LineEntry;
  /** Run was pressed and the server has not answered yet. */
  pressed?: boolean;
  /** The part of the list in which it stays for a moment after a press. */
  part?: Section;
  /** Why the schedule of the job stopped by itself, until it is restarted. */
  halt?: { code: string; reason?: string | null };
  /** The time of the schedule which no run followed. */
  due?: { due: string; reason: string | null; zone?: string | null };
  /** The state of its last run, where the schedule or a run of all says more. */
  was?: State;
  /** Of "left": the last success. */
  good?: string | null;
}

/** What the list learns from the schedule and from the last run of all jobs. */
export interface Facts { cut?: Cut | null; plan?: List | null }

const failedRun = ["failed", "partial", "interrupted"];

/** Say of one registered job what its own last run does not. */
function told(m: Model, { cut, plan }: Facts) {
  if (m.last?.stopped && failedRun.includes(m.state)) m.state = "stopped";
  const pause = plan?.paused?.[m.id];
  if (pause && pause.code !== "schedulePausedByYou") m.halt = { code: pause.code, reason: pause.reason };
  if (m.state === "running" || m.state === "waiting") return;
  const was = m.state;
  if (cut && Object.hasOwn(cut.never, m.id)) {
    Object.assign(m, { was, state: "left" });
    m.good = cut.never[m.id];
    return;
  }
  if (m.state !== "success" && m.state !== "notrun") return;
  const late = plan?.entries.find((e) => e.overdue?.jobs.includes(m.id))?.overdue;
  if (late) {
    Object.assign(m, { was, state: "overdue", due: late });
  } else if (m.halt) Object.assign(m, { was, state: "halted" });
}

/** One row per job, draft or project file. */
export function models(latestJobs: ListRow[], listing: FilesReply, line?: Line | null, pressed?: ReadonlySet<string>, facts: Facts = {}) {
  const result: Model[] = [];
  const known = new Set<string>();
  for (const j of latestJobs) {
    if (j.draft_only) {
      result.push({
        key: "draft:" + j.id,
        kind: "draft",
        id: j.id,
        name: j.name || j.path || j.id.slice(0, 8),
        file: j.path || j.id.slice(0, 8),
        state: "notsaved",
        targets: (j.tables || []).map(table => ({ table })),
        history: [],
        draft: j,
        href: "/?draft=" + encodeURIComponent(j.id),
      });
      continue;
    }
    known.add(j.id);
    result.push({
      key: j.id,
      kind: "job",
      id: j.id,
      name: String(j.name),
      file: j.file || "",
      state: j.last?.status || "notrun",
      targets: j.targets || [],
      history: j.history || [],
      flow: j.flow,
      last: j.last,
      job: j as Partial<FileInfo>,
      draft: j.draft,
      revision: j.revision,
      href: "/?job=" + encodeURIComponent(j.id),
    });
    told(result.at(-1)!, facts);
  }
  for (const file of listing.files) {
    const info = listing.fileInfo[file];
    // A file registered after this answer is already a job row.
    if (!info.update && known.has(info.job)) continue;
    const update = !!info.update;
    result.push({
      key: update ? "file:" + file : info.job,
      kind: update ? "update" : "file",
      id: info.job,
      name: info.name == null ? file : String(info.name),
      file,
      state: update ? "differs" : info.last?.status || "notrun",
      targets: info.targets || [],
      history: info.history || [],
      flow: info.flow,
      last: info.last,
      job: info,
      info,
      href: update ? null : "/?file=" + encodeURIComponent(file),
    });
  }
  // A file which was never applied has its row from the listing of files, and its
  // draft comes apart. It is one job, so the file's row says that it has a draft.
  for (const own of result.filter(m => m.kind === "file")) {
    const at = result.findIndex(m => m.kind === "draft" && (m.draft as DraftRow).path === own.file);
    if (at < 0) continue;
    // It opens as the draft, which can be done even where the file has moved.
    const found = result.splice(at, 1)[0];
    Object.assign(own, { draft: found.draft, href: found.href });
  }
  const drafts = result.filter(m => m.kind === "draft");
  for (const m of drafts) m.twin = drafts.some(other => other !== m && other.name === m.name);
  const jobs = new Map(result.filter(m => m.kind === "job" || m.kind === "file").map(m => [m.id, m]));
  for (const [state, entries] of [["running", line?.running], ["waiting", line?.waiting]] as const)
    for (const entry of entries || []) {
      const m = entry.job === null ? undefined : jobs.get(entry.job);
      if (m && !m.entry) Object.assign(m, { entry, state });
      else
        result.push({
          key: "line:" + entry.id, kind: "line", id: entry.id, name: entry.name, file: "",
          state, targets: [], history: [], entry, href: m?.href ?? null,
        });
    }
  let ahead = line?.running.length ?? 0;
  for (const key of pressed || []) {
    const starts = result.find(m => m.key === key);
    if (!starts || starts.entry) continue;
    // At once, as the line will most likely say it in a moment.
    const waits = !!line && (line.waiting.length > 0 || ahead++ >= line.jobs);
    Object.assign(starts, { pressed: true, state: waits ? "waiting" : "running" });
  }
  return result;
}

/** What runs, what waits and the rest are shown apart. */
export const section = (m: Model): Section => (m.state === "running" || m.state === "waiting" ? m.state : "rest");
export const part = (m: Model) => m.part ?? section(m);
const sections: Section[] = ["running", "waiting", "rest"];

export const needsAttention = (state: State) =>
  ["failed", "partial", "interrupted", "not_run", "held", "left", "overdue", "halted"].includes(state);

export const groups = {
  attention: (m: Model) => needsAttention(m.state),
  running: (m: Model) => m.state === "running",
  ok: (m: Model) => m.state === "success",
};
export type Filter = "all" | keyof typeof groups;

// What a failure held back follows the failures, in the order it would have run.
const rank = (m: Model) =>
  sections.indexOf(section(m)) * 3 + (m.state === "not_run" || m.state === "left" ? 1 : needsAttention(m.state) ? 0 : 2);
// Failures and running jobs are newest first; the rest stay findable by name.
const newest = (m: Model) =>
  (needsAttention(m.state) || m.state === "running") && m.last
    ? Date.parse(m.last.started) * (m.state === "not_run" ? -1 : 1) : 0;
const place = (m: Model) => (m.state === "waiting" ? m.entry?.place ?? Infinity : 0);
let collator: Intl.Collator | undefined;
export function order(a: Model, b: Model) {
  collator ??= new Intl.Collator(lang(), { numeric: true });
  return rank(a) - rank(b) || (place(a) === place(b) ? 0 : place(a) - place(b)) || newest(b) - newest(a) || collator.compare(a.name, b.name) || collator.compare(a.key, b.key);
}

// Building a date formatter is slow, and 200 rows of history need 1,400 dates.
const formats = () => ({
  relative: new Intl.RelativeTimeFormat(lang(), { numeric: "auto" }),
  exact: new Intl.DateTimeFormat(lang(), { dateStyle: "medium", timeStyle: "medium" }),
  clock: new Intl.DateTimeFormat(lang(), { hour: "numeric", minute: "2-digit" }),
});
let built: ReturnType<typeof formats> | undefined;
const format = () => (built ??= formats());

export const exact = (date: Date) => format().exact.format(date);

/** A time that stands alone starts with a capital; one inside a sentence does not. */
export function ago(date: Date, inside = false, now = new Date()) {
  const seconds = (now.getTime() - date.getTime()) / 1000;
  if (seconds < 60) return inside ? t("justNow").toLocaleLowerCase(lang()) : t("justNow");
  if (seconds < 3600) return format().relative.format(-Math.floor(seconds / 60), "minute");
  const clock = format().clock.format(date);
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((day(now).getTime() - day(date).getTime()) / 86400000);
  if (days < 2) {
    const word = format().relative.format(-days, "day");
    const first = inside ? word[0] : word[0].toLocaleUpperCase(lang());
    return first + word.slice(1) + " " + clock;
  }
  return date.toLocaleDateString(lang(), {
    month: "short",
    day: "numeric",
    year: date.getFullYear() === now.getFullYear() ? undefined : "numeric",
  });
}

/** The day of a time, for a sentence: today, yesterday, or the date. */
export function day(date: Date, now = new Date()) {
  const at = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((at(now) - at(date)) / 86400000);
  if (days < 2) return format().relative.format(-Math.max(0, days), "day");
  return date.toLocaleDateString(lang(), { month: "short", day: "numeric" });
}

export const length = (seconds: number | null | undefined) => took(seconds);
export const elapsed = (r: LastRun) => Math.max(0, Math.floor((Date.now() - new Date(r.started).getTime()) / 1000));

export const stepCount = (r: LastRun) =>
  r.completed != null && r.total != null ? t("stepsOf", { done: num(r.completed), total: num(r.total) }) : "";

export function progress(r: LastRun) {
  const active = Object.entries(r.steps || {}).filter(([, s]) => s.status === "running");
  const step = active[0]?.[1] || r.steps?.[r.current!];
  const title = step?.title || active[0]?.[0] || r.current;
  const parts: string[] = title ? [t("lineNow", { step: title })] : [];
  if (active.length > 1) parts.push(t("otherActive", { count: num(active.length - 1) }));
  if (step?.raw) parts.push((step.raw_status === "rawUsed" ? t("rawUsed") + " " : "↓ ") + step.raw);
  const count = stepCount(r);
  if (count) parts.push(count);
  return parts.join(" · ");
}

export function draftTime(draft: { saved_at: string }) {
  const saved = new Date(draft.saved_at);
  return saved.toLocaleString(
    lang(),
    saved.toDateString() === new Date().toDateString()
      ? { timeStyle: "short" }
      : { dateStyle: "medium", timeStyle: "short" },
  );
}

export const rowsText = (n: number) => t(n === 1 ? "rowsCountOne" : "rowsCount", { count: num(n) });

export function changeText(target: Target) {
  const { added, updated, deleted, replaced } = target;
  // A replace from a value on says it as the page of the run does.
  if (replaced?.again || replaced?.removed)
    return [replaced.again ? t("colAgain") + " " + num(replaced.again) : "", replaced.new ? t("colNew") + " " + num(replaced.new) : ""]
      .filter(Boolean).join(" · ") || t("rowsRemoved", { count: rowsText(replaced.removed) });
  if (added == null && updated == null && deleted == null) return "";
  const net = Number(added || 0) - Number(deleted || 0);
  if (net) return t(net > 0 ? "rowsAdded" : "rowsRemoved", { count: rowsText(Math.abs(net)) });
  return Number(updated) ? t("rowsChanged", { count: num(updated) }) : t("sameRowCount");
}

/** Whether the row's name, its file or one of its tables holds the search. */
export const holds = (m: Model, query: string) =>
  !query ||
  [m.name, m.kind === "job" || m.kind === "file" ? m.id : "", m.file, ...m.targets.map(target => target.table)]
    .join("\n")
    .toLowerCase()
    .includes(query);

/** The failed job which holds the most others back, and how many. */
export function holding(rows: Model[]) {
  const held = new Map<string, number>();
  for (const m of rows) {
    const by = m.state === "not_run" ? m.last?.blocked_by?.job : undefined;
    if (by) held.set(by, (held.get(by) ?? 0) + 1);
  }
  let found: { m: Model; count: number } | null = null;
  for (const m of rows) {
    const count = held.get(m.id) ?? 0;
    if (count > (found?.count ?? 0) && m.kind === "job" && m.last && needsAttention(m.state) && m.state !== "not_run") found = { m, count };
  }
  return found;
}

/** What a resume of a run of all would run, said so that it adds up with the
 * line beside it: ``left`` of them, of which ``failed`` have failed. */
export function resumeRest(left: number, failed: number) {
  const rest = left - failed;
  return !failed
    ? t("resumeLeft", { left: num(left) })
    : rest ? t("resumeFailedLeft", { failed: num(failed), left: num(rest) }) : t("resumeFailed", { failed: num(failed) });
}

/** The line of a run of all which was cut. Its counts add up to the total:
 * succeeded, failed, stopped, not yet run, and left out of a resume. */
export function cutSaid(cut: { total: number; ok: number; left: number; failed: number; stopped: number; held?: number; apart: number }) {
  const rest = cut.left - cut.failed - cut.stopped - (cut.held ?? 0);
  return [
    t("cutOk", { total: num(cut.total), ok: num(cut.ok) }),
    cut.failed ? t("cutFailed", { failed: num(cut.failed) }) : "",
    cut.stopped ? t("cutStopped", { stopped: num(cut.stopped) }) : "",
    cut.held ? t("cutHeld", { held: num(cut.held) }) : "",
    rest ? t("cutLeft", { left: num(rest) }) : "",
    cut.apart ? t("cutApart", { count: num(cut.apart) }) : "",
  ].filter(Boolean).join(" · ");
}

/** The page of one run in the history. */
export const runHref = (job: string, run?: string) =>
  "/history?job=" + encodeURIComponent(job) + (run ? "&run=" + encodeURIComponent(run) : "");
