// The chooser of files and folders. Any panel or dialog calls chooseFile.
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { t } from "../../core/i18n";
import { Part, inDialog } from "../../ui/Part";
import { editorRead } from "../../core/server";
import { composing } from "../../core/values";
import { Chooser, type Actions, type Listing, type View } from "./Chooser";
import { parentFolder } from "./logic";

let dialog: HTMLDialogElement, root: Root;
const view: View = { filter: "", needle: "", failed: "", folderOnly: false };
let use: (value: string) => void, request = 0, timer: number | undefined, going = false;
/** Counts the openings: a dialog which failed is drawn again at the next. */
let opening = 0;

const paint = () => flushSync(() => root.render(<Part resetKey={opening} wrap={inDialog}><Chooser view={{ ...view }} actions={actions} /></Part>));
const filterField = () => dialog.querySelector<HTMLInputElement>("#chooserFilter")!;

async function load(body: Record<string, unknown>, navigating: boolean) {
  const id = ++request;
  going = navigating;
  const reply = (await editorRead("browse", body).catch(() => null)) as Listing | null;
  if (id !== request || !dialog.open) return;
  going = false;
  if (!reply?.entries) {
    view.failed = reply?.error || t("browseFailed");
    return paint();
  }
  view.failed = "";
  view.needle = view.filter;
  if (navigating) view.data = { ...reply, complete: !reply.truncated };
  else view.data = { ...view.data!, entries: reply.entries, total: reply.total, truncated: reply.truncated, query: body.query as string };
  paint();
  if (navigating) {
    const nav = dialog.querySelector("#chooserCrumbs")!;
    nav.scrollTop = nav.scrollHeight;
    dialog.querySelector("#chooserList")!.scrollTop = 0;
    filterField().focus();
    // What was typed while the folder was on its way.
    if (view.filter) filtered();
  }
}

function filtered() {
  const data = view.data;
  // Asking the old folder now would drop the one which is on its way.
  if (!data || going) return;
  clearTimeout(timer);
  if (data.complete) {
    view.failed = "";
    view.needle = view.filter;
    paint();
  } else timer = window.setTimeout(() => load({ folder: data.folder, query: view.filter }, false), 150);
}

function open(folder: string) {
  clearTimeout(timer);
  view.filter = "";
  paint();
  void load({ folder }, true);
}

const actions: Actions = {
  open,
  home: () => view.data && open(view.data.home),
  project: () => view.data && open(view.data.project),
  parent: () => open(parentFolder(view.data!.folder)),
  close: () => dialog.close(),
  pick: (value) => {
    dialog.close();
    use(value);
  },
  filter: (text) => {
    view.filter = text;
    paint();
    filtered();
  },
};

function keys(e: KeyboardEvent) {
  if (composing(e)) return;
  const filter = filterField(), data = view.data;
  const list = dialog.querySelector("#chooserList")!;
  const items = [...list.querySelectorAll<HTMLButtonElement>("button:enabled")];
  const at = items.indexOf(document.activeElement as HTMLButtonElement);
  if (e.key === "ArrowDown" && (at >= 0 || e.target === filter)) {
    e.preventDefault();
    // From a filter to what it found, past the way up.
    const found = at < 0 && view.filter ? list.querySelector<HTMLButtonElement>(".chooserItem:enabled") : null;
    (found ?? items[Math.min(at + 1, items.length - 1)])?.focus();
  } else if (e.key === "ArrowUp" && at >= 0) {
    e.preventDefault();
    if (at) items[at - 1].focus();
    else filter.focus();
  } else if (e.key === "Enter" && e.target === filter) {
    e.preventDefault();
    // A capped list must have caught up with the filter first.
    if (view.filter && data && (data.complete || data.query === view.filter)) list.querySelector<HTMLButtonElement>(".chooserItem:enabled")?.click();
  } else if (e.key === "Backspace" && at >= 0 && data) {
    e.preventDefault();
    actions.parent();
  }
}

/** `current` is the path the field holds; `folderOnly` offers to choose a folder. */
export function chooseFile(current: string, chosen: (value: string) => void, folderOnly = false) {
  if (!dialog) {
    dialog = document.createElement("dialog");
    dialog.id = "chooser";
    dialog.setAttribute("aria-labelledby", "chooserTitle");
    dialog.onkeydown = keys;
    dialog.onclose = () => {
      request++;
      clearTimeout(timer);
      view.data = undefined;
      paint();
    };
    // Inside .app, where the page sets the font of its buttons and fields.
    (document.querySelector(".app") ?? document.body).append(dialog);
    root = createRoot(dialog);
  }
  use = chosen;
  opening++;
  Object.assign(view, { data: undefined, filter: "", needle: "", failed: "", folderOnly });
  paint();
  dialog.showModal();
  filterField().focus();
  void load({ path: current }, true);
}
