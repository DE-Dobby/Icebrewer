// The rows of the jobs list and the words in them.
import type { DraftRow, FileInfo, FilesReply, HistoryMark, LastRun, ListRow, RunStatus, Target } from "../api/types.ts";
import { num } from "../core/values.ts";
import { lang, t } from "../core/i18n.ts";

export type State = RunStatus | "notrun" | "notsaved" | "differs";
export type Kind = "draft" | "job" | "file" | "update";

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
  /** The row of the list or of the project files which the model is made from. */
  job?: Partial<FileInfo>;
  info?: FileInfo;
  draft?: { saved_at: string; path?: string | null } | DraftRow | null;
  revision?: string;
  href: string | null;
  twin?: boolean;
}

/** One row per job, draft or project file. */
export function models(latestJobs: ListRow[], listing: FilesReply) {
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
      state: j.waiting ? "waiting" : j.last?.status || "notrun",
      targets: j.targets || [],
      history: j.history || [],
      last: j.last,
      job: j as Partial<FileInfo>,
      draft: j.draft,
      revision: j.revision,
      href: "/?job=" + encodeURIComponent(j.id),
    });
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
      last: info.last,
      job: info,
      info,
      href: update ? null : "/?file=" + encodeURIComponent(file),
    });
  }
  const drafts = result.filter(m => m.kind === "draft");
  for (const m of drafts) m.twin = drafts.some(other => other !== m && other.name === m.name);
  return result;
}

export const needsAttention = (state: State) => ["failed", "partial", "interrupted"].includes(state);

export const groups = {
  attention: (m: Model) => needsAttention(m.state),
  running: (m: Model) => m.state === "running" || m.state === "waiting",
  ok: (m: Model) => m.state === "success",
};
export type Filter = "all" | keyof typeof groups;

const rank = (m: Model) => (needsAttention(m.state) ? 0 : groups.running(m) ? 1 : 2);
// Failures and running jobs are newest first; the rest stay findable by name.
const newest = (m: Model) => (rank(m) < 2 && m.last ? Date.parse(m.last.started) : 0);
let collator: Intl.Collator | undefined;
export function order(a: Model, b: Model) {
  collator ??= new Intl.Collator(lang(), { numeric: true });
  return rank(a) - rank(b) || newest(b) - newest(a) || collator.compare(a.name, b.name) || collator.compare(a.key, b.key);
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

export const length = (seconds: number | null | undefined) => num(seconds, { maximumFractionDigits: 2 }) + t("sec");
export const elapsed = (r: LastRun) => Math.max(0, Math.floor((Date.now() - new Date(r.started).getTime()) / 1000));

export function progress(r: LastRun) {
  const active = Object.entries(r.steps || {}).filter(([, s]) => s.status === "running");
  const step = active[0]?.[1] || r.steps?.[r.current!];
  const title = step?.title || active[0]?.[0] || r.current;
  const parts: string[] = title ? [title] : [];
  if (active.length > 1) parts.push(t("otherActive", { count: num(active.length - 1) }));
  if (step?.raw) parts.push((step.raw_status === "rawUsed" ? t("rawUsed") + " " : "↓ ") + step.raw);
  if (r.completed != null && r.total != null) parts.push(t("stepsOf", { done: num(r.completed), total: num(r.total) }));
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
  const { added, updated, deleted } = target;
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
