// What the jobs page holds, how it lists and what its controls do.
import { readData, send } from "../api/client.ts";
import type {
  AppendRisk, ExampleReply, FilesReply, JobsReply, ListRow, RegisterReply, SuggestReply,
} from "../api/types.ts";
import { num } from "../core/values.ts";
import { lang, t } from "../core/i18n.ts";
import { rdPrevious, rdRuleOf } from "../core/runDate.ts";
import { createStore } from "../core/pageStore.ts";
import { rdAsk } from "../ui/RunDateDialog.tsx";
import { groups, holds, models, order } from "./model.ts";
import type { Filter, Model } from "./model.ts";

export type Empty = "" | "noMatch" | "noJobs";

export const store = createStore({
  /** The rows on screen, in their order. */
  rows: [] as Model[],
  counts: null as Record<Filter, number> | null,
  filter: "all" as Filter,
  unfolded: new Set<string>() as ReadonlySet<string>,
  menuKey: null as string | null,
  busy: false,
  empty: "" as Empty,
  draftSaved: false,
  versionHint: false,
  fileNote: "",
  error: "",
  draftWarning: "",
  skipped: "",
  createOpen: false,
  filename: "",
  openable: false,
  exampleBusy: false,
});

export const id = <T extends HTMLElement = HTMLElement>(name: string) => document.getElementById(name) as T;
const rowOf = (key: string) => document.querySelector<HTMLTableRowElement>(`#items tr[data-id="${CSS.escape(key)}"]`);

export async function project<T extends { error?: string }>(action: string, body: unknown = {}) {
  const data = await readData<T>(await send(action, body));
  if (data.error) throw Error(data.error);
  return data;
}

let latestJobs: ListRow[] | null = null,
  fileData: FilesReply | null = null,
  everyFile: FilesReply | null = null,
  fileRequest = 0;
let running = false,
  acting: string | null = null,
  timer: ReturnType<typeof setTimeout> | undefined,
  poll: AbortController | null | undefined;
let draftArchives: string[] = [];
let actionError = "",
  listError = "",
  following: string | null = null;
// Why the last listing of the project files failed. It is asked again.
let filesError = "";

export const serverHeard = {
  asked: () => store.get().busy || store.get().exampleBusy,
  clear: (sentence: string) => {
    if (actionError === sentence) {
      actionError = "";
      showErrors();
    }
  },
};

export async function listFiles() {
  const request = ++fileRequest;
  try {
    const query = id<HTMLInputElement>("jobSearch").value;
    const data = await project<FilesReply>("files", { query });
    if (request !== fileRequest) return;
    fileData = data;
    if (!query.trim()) everyFile = data;
    if (filesError && actionError === filesError) {
      actionError = "";
      showErrors();
    }
    filesError = "";
  } catch (e) {
    if (request !== fileRequest) return;
    // Files listed before stay listed.
    fileData ||= { files: [], fileInfo: {}, total: 0 };
    actionError = filesError = (e as Error).message;
    showErrors();
  }
  paint();
}

/** A row must not move away from the pointer or the keyboard. */
function heldRow() {
  const hover = matchMedia("(hover: hover)").matches && document.querySelector("#items tr:hover");
  return hover || document.activeElement?.closest("#items tr") || acting || store.get().menuKey;
}

/** The control of a row which has the focus, so that it can have it again
 * after the row has been drawn anew. */
function focusedControl() {
  const active = document.activeElement as HTMLElement | null;
  const row = active?.closest<HTMLElement>("#items tr[data-id]");
  if (!active || !row) return null;
  return {
    active,
    key: row.dataset.id!,
    cell: active.closest<HTMLTableCellElement>("td,th")!.cellIndex,
    name: active.dataset.f,
    action: active.matches(".actions > .primary, .actions > .run"),
  };
}

function refocus(before: ReturnType<typeof focusedControl>) {
  // Safari keeps the focus on a button just hidden until later, then drops it.
  if (!before || (document.activeElement === before.active && !before.active.hidden)) return;
  const cell = (rowOf(before.key)?.children[before.cell] ?? null) as HTMLElement | null;
  if (!cell) return;
  const target = before.name
    ? cell.querySelector<HTMLElement>(`[data-f="${CSS.escape(before.name)}"]`)
    : before.action
      ? cell.querySelector<HTMLElement>(":scope > a:not([hidden]), :scope > .run:not([hidden])")
      : null;
  target?.focus({ preventScroll: true });
}

export function paint(force = false) {
  // Wait for both lists so rows never push each other down on load.
  if (!latestJobs || !fileData) return;
  const all = models(latestJobs, fileData);
  // The search narrows the rows, not the counts on the filters. The server
  // searches the files, so count the last list it sent without a search.
  const listing = everyFile || fileData,
    whole = listing === fileData ? all : models(latestJobs, listing);
  const count = { all: whole.length + Math.max(0, listing.total - listing.files.length) } as Record<Filter, number>;
  for (const name of Object.keys(groups) as (keyof typeof groups)[]) count[name] = whole.filter(groups[name]).length;
  let { filter, menuKey } = store.get();
  if (filter !== "all" && !count[filter] && !heldRow()) filter = "all";
  const query = id<HTMLInputElement>("jobSearch").value.trim().toLowerCase();
  const matches = (m: Model) => (filter === "all" || groups[filter](m)) && holds(m, query);
  const visible = all.filter(matches).sort(order);
  const byKey = new Map(all.map(m => [m.key, m]));
  let keys = visible.map(m => m.key);
  if (!force && heldRow()) {
    const current = [...id("items").children]
      .map(row => (row as HTMLElement).dataset.id!)
      .filter(key => byKey.has(key));
    keys = [...current, ...keys.filter(key => !current.includes(key))];
  }
  if (menuKey && !keys.includes(menuKey)) menuKey = null;
  const more = fileData.total > fileData.files.length;
  const focused = focusedControl();
  store.set({
    rows: keys.map(key => byKey.get(key)!),
    counts: count,
    filter,
    menuKey,
    empty: keys.length ? "" : all.length || query ? "noMatch" : "noJobs",
    draftSaved: all.some(m => m.kind === "job" && m.draft),
    fileNote: more
      ? t("projectFiles") +
        " · " +
        t("fileCount", { shown: num(fileData.files.length), total: num(fileData.total) })
      : "",
  });
  refocus(focused);
  alignTables();
  if (tipFor && !tipFor.isConnected) hideTip();
}

export function alignTables() {
  const pairs = [...document.querySelectorAll("#items tr.multi")].flatMap(row => {
    const names = row.querySelectorAll<HTMLElement>(".tables .pair"),
      counts = row.querySelectorAll<HTMLElement>(".rows .pair");
    return [...names].map((name, i) => [name, counts[i]]);
  });
  for (const pair of pairs) for (const cell of pair) cell.style.height = "";
  const heights = pairs.map(pair => Math.max(...pair.map(cell => cell.offsetHeight)));
  pairs.forEach((pair, i) => {
    if (heights[i]) for (const cell of pair) cell.style.height = heights[i] + "px";
  });
}

function render(jobs: ListRow[]) {
  latestJobs = jobs;
  store.set({ versionHint: jobs.some(j => !j.draft_only && j.changed) });
  const active = (j: ListRow) => !j.draft_only && (j.waiting || j.last?.status === "running");
  running = jobs.some(active);
  if (following && !jobs.some(j => j.id === following && active(j))) {
    following = null;
    actionError = "";
  }
  paint();
}

function showErrors() {
  // A stopped server fails the list and the action in the same words.
  const message = [...new Set([actionError, listError])].filter(Boolean).join("\n");
  store.set({ error: message });
}

interface Request {
  op: string;
  job?: unknown;
  signal?: AbortSignal;
  revision?: string;
  date?: string | null;
}

async function request<T = JobsReply>({ op, job, signal, revision, date }: Request) {
  const response = await send(
    op,
    {
      job,
      revision,
      registered: op === "append-risk",
      date,
      run_id: op === "start" ? crypto.randomUUID().replaceAll("-", "") : undefined,
    },
    signal,
  );
  const data = await readData<JobsReply>(response);
  if (data.error) throw Error(data.error);
  if (op === "start") store.set({ skipped: (data.skip_notes || []).join(" ") });
  if (data.draft_ignored) {
    if (data.draft_aside?.length) draftArchives = data.draft_aside.map(path => t("draftAside") + " " + path);
    const message = [...draftArchives, data.draft_ignored.length ? t("draftIgnored") : ""].join(" ").trim();
    store.set({ draftWarning: message });
  }
  return (op === "append-risk" ? data : data.jobs) as T;
}

export function schedule(delay: number) {
  clearTimeout(timer);
  poll?.abort();
  if (!document.hidden) timer = setTimeout(refresh, delay);
}

async function refresh() {
  const controller = (poll = new AbortController());
  try {
    const jobs = await request<ListRow[]>({ op: "list", signal: controller.signal });
    if (controller.signal.aborted) return;
    // A file run outside the editor has its own progress to follow.
    if (filesError || (fileData && Object.values(fileData.fileInfo).some(f => f.last?.status === "running")))
      listFiles();
    render(jobs);
    listError = "";
  } catch (e) {
    if (controller.signal.aborted) return;
    listError = (e as Error).message;
  }
  showErrors();
  poll = null;
  schedule(store.get().busy || running ? 1000 : 4000);
}

async function act(op: string, m: Model) {
  if (store.get().busy || (op === "delete" && !confirm(t("confirm")))) return;
  // Disabling the pressed button drops the keyboard focus, so note it first.
  const from = document.activeElement?.matches(".actions :focus-visible")
    ? (document.activeElement as HTMLElement)
    : null;
  // A job with a run date says which day it is about to run.
  const rule = m.job?.run_date ?? m.info?.run_date;
  let date: string | null | undefined;
  // Starting over offers the failed run's date first.
  const again = op === "restart" ? m.last?.run_date : undefined;
  if (op === "restart") op = m.kind === "file" ? "run-file" : "start";
  if (rule && (op === "start" || op === "run-file")) {
    date = await rdAsk({
      title: t("rdRunTitle", { job: m.name }),
      job: m.file || rule.file,
      rule: rdRuleOf(rule),
      modes: rule.modes,
      date: again,
      lookup: day => rdPrevious(m.kind === "file" ? { filename: m.file } : m.id, day),
    });
    if (!date || store.get().busy) return;
  }
  acting = m.key;
  following = null;
  let job = m.id,
    revision = m.revision;
  store.set({ busy: true });
  schedule(100);
  try {
    if (op === "register" || op === "run-file") {
      const { file, info } = m;
      const done = await project<RegisterReply>("register", {
        filename: file,
        revision: info!.revision,
        applied: info!.applied,
      });
      [job, revision] = [done.job, done.revision];
      const relisted = listFiles();
      if (op === "register") {
        actionError = "";
        await relisted;
        return;
      }
      op = "start";
    }
    if (op === "start") {
      const check = () => request<AppendRisk>({ op: "append-risk", job, revision, date });
      let risk = await check(),
        changed = false;
      while (changed || risk.repeated_appends.length) {
        const tables = risk.repeated_appends.map(table => `${table} (${risk.repeated_files[table].join(", ")})`);
        const warning = tables.length ? t("sameContent", { tables: tables.join(", ") }) : "";
        if (!confirm((changed ? t("inputChanged") + " " : "") + warning)) return;
        const current = await check();
        if (current.input_revision === risk.input_revision) break;
        risk = current;
        changed = true;
      }
    }
    const jobs = await request<ListRow[]>({ op, job, revision, date });
    schedule(0);
    render(jobs);
    if (op === "delete") listFiles();
    actionError = listError = "";
  } catch (e) {
    actionError = (e as Error).message;
    if (op === "start" && actionError === t("jobRunning")) following = job;
  } finally {
    acting = null;
    store.set({ busy: false });
    schedule(0);
    showErrors();
    if (from && document.activeElement === document.body) {
      const cell = rowOf(m.key)?.querySelector(".actions");
      const back = [from, ...(cell?.querySelectorAll<HTMLElement>(".primary, .run, .more") || [])].find(
        e => e.isConnected && !e.hidden && !(e as HTMLButtonElement).disabled,
      );
      back?.focus({ preventScroll: true });
    }
  }
}

export function closeActions(restore = false) {
  const { menuKey } = store.get();
  if (!menuKey) return;
  const row = rowOf(menuKey);
  store.set({ menuKey: null });
  if (restore) row?.querySelector<HTMLElement>(".more")?.focus();
}

/** A click on one of the buttons of the rows. */
export function press(button: HTMLButtonElement) {
  if (button.disabled) return;
  const row = button.closest("tr")!;
  const m = store.get().rows.find(model => model.key === row.dataset.id);
  if (button.classList.contains("more")) {
    const open = store.get().menuKey !== m!.key;
    closeActions();
    if (open) {
      store.set({ menuKey: m!.key });
      (button.nextElementSibling!.firstElementChild as HTMLElement | null)?.focus();
    }
    return;
  }
  if (button.classList.contains("fold")) {
    const unfolded = new Set(store.get().unfolded);
    if (!unfolded.delete(m!.key)) unfolded.add(m!.key);
    const cell = button.closest("td")!;
    store.set({ unfolded });
    alignTables();
    cell.querySelector<HTMLElement>(".fold")!.focus();
    return;
  }
  closeActions(true);
  if (button.dataset.op) act(button.dataset.op, m!);
}

/** Arrow keys walk the run history, which is one stop in the tab order. */
export function walkHistory(e: { target: EventTarget; key: string; preventDefault: () => void }) {
  const mark = (e.target as Element).closest<HTMLElement>(".history a");
  if (!mark || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  const marks = [...mark.parentElement!.querySelectorAll("a")];
  const at = marks.indexOf(mark as HTMLAnchorElement);
  const next =
    marks[
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? marks.length - 1
          : Math.max(0, Math.min(marks.length - 1, at + (e.key === "ArrowLeft" ? -1 : 1)))
    ];
  next.focus();
}

let tipFor: HTMLElement | null = null;
function hideTip() {
  tipFor?.removeAttribute("aria-describedby");
  tipFor = null;
  id("tip").hidden = true;
}
function showTip(e: Event) {
  const el = (e.target as Element).closest?.<HTMLElement>("[data-tip]");
  if (!el) return;
  // A clipped progress line needs its full text; a short one does not.
  if (el.classList.contains("line") && el.scrollWidth <= el.clientWidth) return;
  hideTip();
  tipFor = el;
  const tip = id("tip");
  tip.textContent = el.dataset.tip!;
  tip.hidden = false;
  // The accessible name of a history mark already says the same words.
  if (el.tagName !== "A") el.setAttribute("aria-describedby", "tip");
  const box = el.getBoundingClientRect(),
    size = tip.getBoundingClientRect();
  tip.style.left = Math.max(4, Math.min(innerWidth - size.width - 4, box.left + box.width / 2 - size.width / 2)) + "px";
  tip.style.top = (box.top - size.height - 6 < 4 ? box.bottom + 6 : box.top - size.height - 6) + "px";
}

export function choose(filter: Filter) {
  store.set({ filter });
  paint(true);
}

export function search() {
  paint(true);
  listFiles();
}

export function toggleCreate() {
  const createOpen = !store.get().createOpen;
  store.set({ createOpen });
  id(createOpen ? "jobName" : "newJob").focus();
}

let suggestion: Promise<SuggestReply> | null = null;
export async function suggest(typed: string) {
  const name = typed.trim();
  store.set({ openable: false, filename: "" });
  suggestion = null;
  if (!name) return;
  const pending = (suggestion = project<SuggestReply>("suggest", { name }));
  try {
    const { filename } = await pending;
    if (pending !== suggestion || !id<HTMLInputElement>("jobName").value.trim()) return;
    store.set({ filename, openable: true });
  } catch (e) {
    if (pending === suggestion) store.set({ filename: (e as Error).message });
  }
}

/** Enter in the name waits for the server's file name, then opens it. */
export function openWhenSuggested() {
  const pending = suggestion;
  pending?.then(
    () => {
      if (suggestion === pending && store.get().createOpen && store.get().openable)
        id<HTMLFormElement>("create").requestSubmit();
    },
    () => {},
  );
}

export function openNewJob() {
  if (store.get().openable) location.href = "/?file=" + encodeURIComponent(store.get().filename) + "&new";
}

export async function startExample(button: HTMLButtonElement) {
  store.set({ exampleBusy: true });
  actionError = "";
  showErrors();
  try {
    const made = await project<ExampleReply>("example", { lang: lang() });
    location.href = "/?file=" + encodeURIComponent(made.file);
  } catch (e) {
    actionError = (e as Error).message;
    showErrors();
    store.set({ exampleBusy: false });
    // Disabling it dropped the keyboard focus.
    if (document.activeElement === document.body) button.focus({ preventScroll: true });
  }
}

/** What the page listens to and asks for once it is on screen. */
export function start() {
  const release = () => setTimeout(paint, 0);
  document.addEventListener("click", e => {
    if (!(e.target as Element).closest(".actions")) closeActions();
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    hideTip();
    closeActions(true);
  });
  document.addEventListener("focusin", e => {
    const { menuKey } = store.get();
    if (menuKey && (e.target as Element).closest("tr")?.dataset.id !== menuKey) closeActions();
  });
  const items = id("items");
  items.addEventListener("pointerout", e => {
    const row = (e.target as Element).closest("tr");
    if (row && !row.contains(e.relatedTarget as Node)) release();
  });
  items.addEventListener("focusout", release);
  for (const type of ["pointerover", "focusin"]) document.addEventListener(type, showTip);
  for (const type of ["pointerout", "focusout"])
    document.addEventListener(type, e => {
      if ((e.target as Element).closest?.("[data-tip]") === tipFor) hideTip();
    });
  addEventListener("scroll", hideTip, true);
  new ResizeObserver(alignTables).observe(id("jobs").parentElement!);
  // The column headings stick under the title bar, whatever its height.
  new ResizeObserver(([entry]) =>
    id("jobs").style.setProperty("--bar", (entry.target as HTMLElement).offsetHeight + "px"),
  ).observe(document.querySelector(".heading")!);
  window.addEventListener("pageshow", e => {
    if (e.persisted) listFiles();
  });
  document.addEventListener("visibilitychange", () => schedule(0));
  listFiles();
  schedule(0);
}
