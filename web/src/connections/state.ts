// What the connections page holds and what its controls do (connection-form.html
// does the same for the editor: a fix goes into both).
import { pick } from "../ai/pick/Pick";
import { readPlain, send } from "../api/client.ts";
import type { Connection, ConnectionKind, ConnectionsReply, ParallelReply, Budget } from "../api/types.ts";
import { num, sharedSize } from "../core/values.ts";
import { t } from "../core/i18n.ts";
import { createStore } from "../core/pageStore.ts";
import { can, onMe } from "../core/can.ts";
import { database, fieldState, fieldsFor, keys, masked, parseAddress } from "./model.ts";
import type { FieldKey } from "./model.ts";
import { drop, read } from "../core/kept-in-browser.ts";
import { unsaved } from "../core/unsaved.ts";

/** The words beside a connection, and their class. */
export interface Said {
  text: string;
  cls: string;
}

export interface Layout {
  manual: boolean;
  kind: string;
  fields: Record<FieldKey, { required: boolean; hidden: boolean }>;
  detected: string;
  secureHidden: boolean;
}

export const store = createStore({
  moved: null as Connection | null,
  notice: "",
  data: null as ConnectionsReply | null,
  /** Counts the lists shown: each one is drawn anew. */
  listing: 0,
  said: {} as Record<string, Said>,
  pressed: "",
  open: false,
  editing: null as Connection | null,
  layout: null as Layout | null,
  warning: false,
  feedback: "",
  anyway: false,
  saving: false,
  /** A pasted web address which the person has not said what it is. */
  choosing: false,
});

/** What the fields of the form hold, to tell a change from a look. */
const filled = () =>
  [...id<HTMLFormElement>("form").elements]
    .map((e) => e as HTMLInputElement)
    .map((e) => (e.type === "checkbox" ? String(e.checked) : (e.value ?? "")))
    .join("\n");
let opening = "";
unsaved(() => store.get().open && filled() !== opening);

export const id = <T extends HTMLElement = HTMLInputElement>(name: string) => document.getElementById(name) as T;

export const adding = () => location.search === "?add";
export const draft = () =>
  (adding() || location.search === "?back") &&
  (JSON.parse(read("sessionStorage", "connectionReturn") || "null") as { url: string } | null);
let returnTo: { url: string } | null | false = false;

let manual = false,
  suggested = "",
  parsed = "",
  busy = false;
// The address and the endpoint as they are, where the page shows less of them.
let pasted: ReturnType<typeof parseAddress> | null = null;
let held = { shown: "", real: "" };
function putEndpoint(real: string) {
  held = { shown: masked(real), real };
  id("endpoint").value = held.shown;
}
const valueOf = (key: FieldKey) => (key === "endpoint" && id(key).value === held.shown ? held.real : id(key).value);
// Counts openings and closings: a late answer belongs to the form which asked.
let opened = 0;
const status = new Map<string, string>();
let revision: string | undefined;
// What an edit was filled from: a save against a changed file says so.
let filledFrom: string | undefined;

export function finish() {
  if (!returnTo || new URL(returnTo.url).origin !== location.origin) return;
  drop("sessionStorage", "connectionReturn");
  location.replace(returnTo.url);
}

async function api(data: Record<string, unknown>) {
  data.revision ??= revision;
  const reply = await readPlain<ConnectionsReply>(await send("connections", data));
  if (reply.error) throw Error(reply.error);
  if (reply.revision) revision = reply.revision;
  return reply;
}

export const connectionId = (item: Connection) => item.origin + item.name;

function show(data: ConnectionsReply) {
  const fixed = data.override;
  const otherCatalog = data.items.some(item => item.kind === "catalog" && item.name !== "local");
  const notice =
    fixed && (fixed !== data.catalog || otherCatalog || data.catalog !== "local")
      ? t("connOverride", { location: fixed === "local" ? t("connLocal") : fixed })
      : "";
  const said: Record<string, Said> = {};
  for (const item of [{ name: "local", kind: "catalog", origin: "local" } as Connection, ...data.items]) {
    const key = connectionId(item);
    const text = status.get(key) || (item.origin === "local" || item.kind === "api" ? "" : t("connIdle"));
    said[key] = { text, cls: status.get(key) === "✓ " + t("connOK") ? "status ok" : "status" };
  }
  store.set({ notice, data, listing: store.get().listing + 1, said });
}

function say(key: string, value: Partial<Said>) {
  const said = store.get().said;
  store.set({ said: { ...said, [key]: { ...said[key], ...value } } });
}

/** One button of a row: one action at a time, and its failure beside the row. */
async function press(item: Connection, button: string, act: () => Promise<void> | void) {
  if (busy) return;
  busy = true;
  const key = connectionId(item);
  const pressed = store.get().listing + ":" + key + ":" + button;
  store.set({ pressed });
  try {
    await act();
  } catch (e) {
    say(key, { text: (e as Error).message, cls: "error" });
  } finally {
    busy = false;
    store.set({ pressed: "" });
  }
}

export const use = (item: Connection) =>
  press(item, "use", async () => show(await api({ action: "use", name: item.name, origin: item.origin })));

export const edit = (item: Connection) => press(item, "edit", () => openForm(item));

export const tryIt = (item: Connection) =>
  press(item, "try", async () => {
    const key = connectionId(item);
    say(key, { text: t("connSaving") });
    await api({ action: "test", name: item.name, origin: item.origin });
    status.set(key, "✓ " + t("connOK"));
    say(key, { text: status.get(key)!, cls: "ok" });
  });

export const remove = (item: Connection) =>
  press(item, "remove", async () => {
    const args = { action: "remove", name: item.name };
    const d = await api({ ...args });
    if (confirm(item.name + " · " + t("connConfirm") + " " + (Array.isArray(d.confirm) ? d.confirm.join(", ") || "—" : num(d.confirm!)))) {
      const result = await api({ ...args, confirm: d.confirm });
      if (result.confirm) throw Error(t("connConfirm"));
      status.delete(connectionId(item));
      show(result);
    }
  });

/** Draws the form again for what its fields now say. */
function layout() {
  const kind = id<HTMLSelectElement>("kind").value,
    db = database(kind),
    address = id("address").value;
  const fields = fieldState(kind, manual, address, key => !!id(key).value);
  const kinds: Record<string, string> = {
    postgres: t("kindPostgreSQL"),
    mysql: t("kindMySQL"),
    s3: t("kindS3"),
    catalog: t("connCatalog"),
    api: t("kindApi"),
    ai: "AI",
  };
  store.set({
    layout: {
      manual,
      kind,
      fields,
      detected: manual || !address ? "" : kinds[kind],
      secureHidden: kind === "api" || (!db && !manual && !id("endpoint").value),
    },
    warning: !id("tls").checked,
  });
}

export function tlsChanged() {
  store.set({ warning: !id("tls").checked });
}

// Counts the changes of the form: a test which ends late says what it found, but
// "Save anyway" would save values which it did not test.
let edits = 0;
export function resetError() {
  edits++;
  store.set({ feedback: "", anyway: false });
}

export function openForm(item: Connection | null = null) {
  opened++;
  manual = !!item;
  suggested = parsed = "";
  id<HTMLFormElement>("form").reset();
  resetError();
  pasted = null;
  held = { shown: "", real: "" };
  filledFrom = revision;
  store.set({ editing: item, choosing: false, moved: null });
  id("secret").value = "";
  if (item) {
    for (const key of ["name", "kind", ...keys]) id(key).value = String(item[key as keyof Connection] ?? "");
    if (item.endpoint) putEndpoint(item.endpoint);
    id("tls").checked = item.tls !== false;
  }
  store.set({ open: true });
  layout();
  opening = filled();
  id(manual ? "kind" : "address").focus();
}

function closeForm() {
  opened++;
  store.set({ open: false });
  id<HTMLFormElement>("form").reset();
  id("secret").value = "";
  id("open").focus();
}

export function cancel() {
  if (returnTo) finish();
  else closeForm();
}

export function enterFields() {
  manual = true;
  layout();
  id("kind").focus();
}

export const reload = () => api({ action: "list" }).then(show, () => {});

/** An AI is chosen, tested and saved in one place, here and on the job. */
export function pickAi(address?: string) {
  if (store.get().open) closeForm();
  void pick(reload, address);
}

export function kindChanged() {
  if (id<HTMLSelectElement>("kind").value === "ai") return pickAi();
  id("secret").value = "";
  layout();
}

export function paste(text: string) {
  resetError();
  const address = id("address");
  address.value = "";
  id("secret").value = "";
  for (const key of keys) id(key).value = "";
  pasted = null;
  held = { shown: "", real: "" };
  store.set({ choosing: false });
  try {
    const found = parseAddress(text);
    if (!id("name").value || id("name").value === suggested) {
      suggested = found.suggested;
      id("name").value = suggested;
    }
    // A web address may hold a key: less of it stands there than was pasted.
    address.value = parsed = masked(found.href);
    if (!found.kind) {
      pasted = found;
      store.set({ choosing: true });
      return;
    }
    if (found.kind === "ai" && !store.get().editing) return pickAi(found.href);
    fill(found, found.kind);
  } catch {
    store.set({ feedback: t("connAddress") });
  }
}

function fill(found: ReturnType<typeof parseAddress>, kind: string) {
  id("kind").value = kind;
  for (const [key, value] of Object.entries(found.values)) id(key).value = value;
  if (found.values.endpoint) putEndpoint(found.values.endpoint);
  // An AI elsewhere without encryption is the person's own word, not the paste's.
  id("tls").checked = kind === "ai" || found.tls;
  id("secret").value = found.password;
  layout();
}

/** What the person says a pasted web address is. Nothing was asked of it. */
export function choose(kind: "api" | "catalog" | "ai") {
  const found = pasted;
  if (!found) return;
  pasted = null;
  resetError();
  store.set({ choosing: false });
  if (kind === "ai") return pickAi(found.href);
  if (kind !== "api") return fill(found, kind);
  // The whole address is the secret, typed hidden and shown nowhere again.
  id("kind").value = kind;
  id("address").value = parsed = "";
  id("name").value = id("name").value === suggested ? (suggested = "api") : id("name").value;
  manual = true;
  layout();
  id("secret").value = found.href;
  id("name").focus();
}

export const addressChanged = () => {
  if (id("address").value !== parsed) paste(id("address").value);
};

export async function save(anyway: boolean) {
  if (busy) return;
  const kind = id<HTMLSelectElement>("kind").value as ConnectionKind;
  if (pasted) {
    store.set({ feedback: t("connChooseFirst") });
    return;
  }
  if (!manual && (!parsed || parsed !== id("address").value)) {
    store.set({ feedback: t("connAddress") });
    return;
  }
  const body: Record<string, unknown> = {
    action: store.get().editing ? "edit" : "add",
    name: id("name").value,
    kind,
    secret: id("secret").value,
    tls: id("tls").checked,
    anyway,
    ...(store.get().editing && { revision: filledFrom }),
  };
  for (const key of fieldsFor(kind)) body[key] = valueOf(key);
  const form = opened, tested = edits;
  busy = true;
  store.set(anyway ? { saving: true, feedback: "" } : { saving: true, feedback: t("connSaving") });
  try {
    const result = await api(body);
    if (result.failure) {
      if (form !== opened) return;
      store.set({ feedback: result.failure, anyway: tested === edits });
      return;
    }
    // Nothing was asked of the service of an API: only the code knows how.
    status.set("saved" + body.name, kind === "api" ? t("connApiSaved") : anyway ? t("connSaved") : "✓ " + t("connOK"));
    if (form !== opened) return show(result);
    closeForm();
    if (adding() && returnTo && database(kind)) return finish();
    show(result);
  } catch (e) {
    if (form === opened && !(await changedMeanwhile(e as Error))) store.set({ feedback: (e as Error).message });
  } finally {
    busy = false;
    store.set({ saving: false });
  }
}

/** Whether an edit was refused because the file moved on: then what it holds
 * now is shown, and the person chooses. */
async function changedMeanwhile(e: Error) {
  const editing = store.get().editing;
  if (!editing) return false;
  const list = await api({ action: "list" }).catch(() => null);
  if (!list || list.revision === filledFrom) return false;
  show(list);
  const now = list.items.find((x) => x.name === editing.name && x.origin === editing.origin) ?? null;
  store.set({ feedback: now ? "" : e.message, moved: now });
  return true;
}

export function useFile() {
  openForm(store.get().moved);
}

export function useMine() {
  filledFrom = revision;
  store.set({ moved: null });
  void save(false);
}

export const parallel = createStore({ shown: false, saving: false, custom: false, message: "", first: "", invalid: "" });
let parallelRevision: string | undefined;
// The choice and the number as they were last read or saved.
let parallelSaved = "";
const parallelFields = () => id<HTMLSelectElement>("parallelMode").value + " " + id("parallelValue").value;
unsaved(() => parallel.get().shown && !!parallelSaved && parallelFields() !== parallelSaved);

async function parallelSettings(saving: boolean) {
  const mode = id<HTMLSelectElement>("parallelMode"),
    value = id("parallelValue");
  parallel.set({ saving: true });
  try {
    const payload = saving
      ? { value: mode.value === "auto" ? "auto" : Number(value.value), revision: parallelRevision }
      : {};
    const data = await readPlain<ParallelReply>(await send("parallel", payload));
    if (data.error) throw Error(data.error);
    parallelRevision = data.revision;
    parallel.set({ first: t("parallelDefault") + " · " + data.default });
    mode.value = data.saved === "auto" ? "auto" : "custom";
    value.value = mode.value === "custom" ? String(data.saved) : "";
    modeChanged();
    parallelSaved = parallelFields();
    parallel.set(saving ? { shown: true, message: t("saved") } : { shown: true });
  } catch (e) {
    parallel.set({ shown: true, message: (e as Error).message });
  } finally {
    parallel.set({ saving: false });
  }
}

export function modeChanged() {
  parallel.set({ custom: id<HTMLSelectElement>("parallelMode").value !== "auto", message: "" });
}

export function parallelTyped() {
  parallel.set({ message: "", invalid: "" });
}

export function saveParallel() {
  const value = id("parallelValue");
  const whole = /^\d+$/.test(value.value) && +value.value >= 1 && +value.value <= 9999;
  const wrong = !value.hidden && !whole;
  parallel.set({ invalid: String(wrong) });
  if (wrong) {
    parallel.set({ message: t("parallelRange") });
    value.focus();
    return;
  }
  parallelSettings(true);
}

export const memoryLabel = createStore({ text: "" });

let limitAsked = 0;
export async function showMemoryLimit() {
  const mine = ++limitAsked;
  let d: Budget;
  try {
    d = await readPlain<Budget>(await send("budget", {}));
  } catch (e) {
    if (mine !== limitAsked) return;
    // The button is named meanwhile, and a lost request is asked again.
    memoryLabel.set({ text: t("memoryPanel") });
    if ((e as Error).name === "TypeError") setTimeout(() => mine === limitAsked && showMemoryLimit(), 2000);
    return;
  }
  // An older answer may come last.
  if (mine !== limitAsked) return;
  memoryLabel.set({
    text: d.memory ? t("memEach", { memory: sharedSize(d.memory), jobs: num(d.at_once) }) : t("memoryPanel"),
  });
}

export function serverHeard(sentence: string) {
  const { notice, feedback, said, data } = store.get();
  if (feedback === sentence) store.set({ feedback: "" });
  if (notice === sentence) {
    store.set({ notice: "" });
    api({}).then(show).catch(e => store.set({ notice: e.message }));
  } else if (data && Object.values(said).some(s => s.text === sentence)) show(data);
}

/** What the page asks for once it is on screen. */
/** Who may add, change and remove connections. */
export const manages = () => can("connections", { action: "add" });
/** The settings of this computer, which an administrator alone changes. */
export const setsParallel = () => can("parallel", { value: "auto" });
export const setsMemory = () => can("budget", { choice: "light" });

export function start() {
  returnTo = draft();
  api({})
    .then(data => {
      show(data);
      if (adding() && manages() && !store.get().open) openForm();
    })
    .catch(e => store.set({ notice: e.message }));
  let parallelRead = false, memoryRead = false;
  const settings = () => {
    if (!parallelRead && (parallelRead = setsParallel())) parallelSettings(false);
    if (!memoryRead && (memoryRead = setsMemory())) showMemoryLimit();
  };
  settings();
  onMe(settings);
}
