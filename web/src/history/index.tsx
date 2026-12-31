// The way in from the work screen. The history stands where the canvas was, with
// its records at the right; what was on the canvas stays as it was under it. A
// job file which was written meanwhile is read again on leaving.
import { createRoot } from "react-dom/client";
import { commands } from "../editor/menu.ts";
import { t } from "../core/i18n.ts";
import { selectStep, setTab, state, subscribe } from "../core/store.ts";
import { view as range } from "../ui/range.ts";
import { ask } from "./api.ts";
import { lookHeld, noteStatus } from "./held.ts";
import { file, refresh } from "../core/session.ts";
import { Screen } from "../editor/history-later.tsx";
import type { Wanted } from "./Screen.tsx";
import type { Status } from "./types.ts";
import "./history.css";

// A range of dates has no run to watch between two of its days, and still has
// the job: a record put back then would end it.
const watched = () => !!(state.liveRun || state.localRun) || range.get().range?.status === "running";

/** Closes the history where it is open. */
let shut: ((reload: boolean) => void) | null = null;

const button = () => document.getElementById("railChanges");

export function openHistory(wanted?: Wanted) {
  if (shut) return shut(false);
  if (watched()) return;
  const host = document.createElement("div");
  // A job whose file cannot be read takes no clicks, so the history stands over all of it.
  host.className = "hsHost" + (state.unopened ? " over" : "");
  (state.unopened ? document.body : document.querySelector(".app .mid")!).append(host);
  const root = createRoot(host);
  let wrote = false;
  shut = (reload) => {
    shut = null;
    root.unmount();
    host.remove();
    button()?.setAttribute("aria-pressed", "false");
    if (reload || wrote) location.reload();
    else (button()?.offsetParent ? button() : document.getElementById("more"))?.focus();
  };
  root.render(
    <Screen
      wanted={wanted}
      onClose={(reload) => shut?.(reload)}
      // This page wrote it, so it takes it at once: no notice of another's change.
      onWrote={() => {
        wrote = true;
        void refresh(false, true);
      }}
      onStep={(key) => {
        shut?.(false);
        selectStep(key);
        setTab("main");
      }}
    />,
  );
  button()?.setAttribute("aria-pressed", "true");
}
commands.changes = () => openHistory();

/** The address of one change, as the record of who did what links to it. */
function addressed(): Wanted | undefined {
  const address = new URLSearchParams(location.search);
  const record = address.get("change"), since = address.get("since") ?? undefined;
  if (!record) return;
  // A reload of the page does not open it once more.
  address.delete("change");
  address.delete("since");
  history.replaceState(null, "", "?" + address);
  return { record, since };
}

// A run is watched on the canvas.
const leave = () => {
  if (shut && watched()) shut(false);
};
subscribe(leave);
range.subscribe(leave);

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && shut && !document.querySelector("dialog[open]") && !e.defaultPrevented) shut(false);
});

// A job file with the marks of a merge does not open. The history can put a record back.
let asked = false;
subscribe(() => {
  if (asked || !state.unopened || !state.alert) return;
  asked = true;
  ask<Status>("status").then((status) => {
    noteStatus(status);
    const file = new URLSearchParams(location.search).get("file");
    // Without a name the editor was started with its file.
    if (!state.unopened || !(file ? file in status.marked : Object.keys(status.marked).length)) return;
    const bar = document.createElement("div");
    bar.className = "hsRefused";
    bar.setAttribute("role", "alert");
    const words = document.createElement("span"), open = document.createElement("button");
    words.textContent = t(status.held ? "histRefusedHeld" : "histRefusedMerge");
    open.type = "button";
    open.className = "bt p";
    open.textContent = t("histTitle");
    open.onclick = () => openHistory();
    bar.append(words, open);
    document.body.append(bar);
  }, () => {});
});

// After a file was read or saved. Also on coming back to the window and when the
// server says that the file changed: a record may have been made, or a merge
// finished, in a terminal or another tab. Only the marks beside the job's name
// are drawn again, so what is being typed stays as it is.
let saved: unknown;
subscribe(() => {
  if (file.savedSteps === saved) return;
  saved = file.savedSteps;
  if (state.unopened) return;
  void lookHeld();
  const wanted = addressed();
  if (wanted) openHistory(wanted);
});
const look = () => void (state.unopened || lookHeld());
window.addEventListener("focus", look);
file.onElsewhere = look;
