// What the connections page holds and what its controls do (connection-form.html
// does the same for the editor: a fix goes into both).
import { readPlain, send } from "../api/client.ts";
import type { Connection, ConnectionKind, ConnectionsReply, ParallelReply, Budget } from "../api/types.ts";
import { num, sharedSize } from "../core/values.ts";
import { lang, t } from "../core/i18n.ts";
import { createStore } from "../core/pageStore.ts";
import { database, fieldState, fieldsFor, keys, parseAddress } from "./model.ts";
import type { FieldKey } from "./model.ts";
import { drop, read } from "../core/kept-in-browser.ts";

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
});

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
// Counts openings and closings: a late answer belongs to the form which asked.
let opened = 0;
const status = new Map<string, string>();
let revision: string | undefined;

export function finish() {
  if (!returnTo || new URL(returnTo.url).origin !== location.origin) return;
  drop("sessionStorage", "connectionReturn");
  location.replace(returnTo.url);
}

async function api(data: Record<string, unknown>) {
  data.revision = revision;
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
    const text = status.get(key) || (item.origin === "local" ? "" : t("connIdle"));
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
    if (confirm(item.name + " · " + t("connConfirm") + " " + (d.confirm!.join(", ") || "—"))) {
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
  };
  store.set({
    layout: {
      manual,
      kind,
      fields,
      detected: manual || !address ? "" : kinds[kind],
      secureHidden: !db && !manual && !id("endpoint").value,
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
  store.set({ editing: item });
  id("secret").value = "";
  if (item) {
    for (const key of ["name", "kind", ...keys]) id(key).value = String(item[key as keyof Connection] ?? "");
    id("tls").checked = item.tls !== false;
  }
  store.set({ open: true });
  layout();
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

export function kindChanged() {
  id("secret").value = "";
  layout();
}

export function paste(text: string) {
  resetError();
  const address = id("address");
  address.value = "";
  id("secret").value = "";
  for (const key of keys) id(key).value = "";
  try {
    const found = parseAddress(text);
    id("kind").value = found.kind;
    for (const [key, value] of Object.entries(found.values)) id(key).value = value;
    id("tls").checked = found.tls;
    if (!id("name").value || id("name").value === suggested) {
      suggested = found.suggested;
      id("name").value = suggested;
    }
    address.value = parsed = found.href;
    id("secret").value = found.password;
    layout();
  } catch {
    store.set({ feedback: t("connAddress") });
  }
}

export const addressChanged = () => {
  if (id("address").value !== parsed) paste(id("address").value);
};

export async function save(anyway: boolean) {
  if (busy) return;
  const kind = id<HTMLSelectElement>("kind").value as ConnectionKind;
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
  };
  for (const key of fieldsFor(kind)) body[key] = id(key).value;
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
    status.set("saved" + body.name, anyway ? t("connSaved") : "✓ " + t("connOK"));
    if (form !== opened) return show(result);
    closeForm();
    if (adding() && returnTo && database(kind)) return finish();
    show(result);
  } catch (e) {
    if (form === opened) store.set({ feedback: (e as Error).message });
  } finally {
    busy = false;
    store.set({ saving: false });
  }
}

export function changeLanguage() {
  const next = lang() === "ko" ? "en" : "ko";
  document.cookie = "lang=" + next + "; Path=/; Max-Age=31536000; SameSite=Strict";
  location.reload();
}

export const parallel = createStore({ shown: false, saving: false, custom: false, message: "", first: "", invalid: "" });
let parallelRevision: string | undefined;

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
export function start() {
  returnTo = draft();
  api({})
    .then(data => {
      show(data);
      if (adding() && !store.get().open) openForm();
    })
    .catch(e => store.set({ notice: e.message }));
  parallelSettings(false);
  showMemoryLimit();
}
