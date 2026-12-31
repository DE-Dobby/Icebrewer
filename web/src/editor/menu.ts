// The menus of the old editor (popup and menu of index.html). Each builds and
// removes elements of its own at the end of .app.
import { flushSync } from "react-dom";
import { t } from "../core/i18n";
import { has } from "../core/can";
import { bandOf, kindText, type Band } from "../core/kinds";
import { num, sharedSize } from "../core/values";
import { readData, request } from "../core/server";
import { redraw } from "../core/store";
import { closeWide } from "../core/code-files";
import type { Kind } from "../core/types";

const icons: Record<string, string> = {
          changes: "M3 6H8 M3 6V1.5 M3 6a6 6 0 1 1-.8 4",
          logs: "M2 2v4h4 M2 6a6 6 0 1 1 0 4 M8 4v4l3 2",
          tidy: "M1 2h6v4H1z M10 4h5 M9 10h6v4H9z M1 12h5",
          connectionsButton: "M6 6l3-3a3 3 0 0 1 4 4l-2 2 M10 10l-3 3a3 3 0 0 1-4-4l2-2 M6 10l4-4",
          memoryButton: "M3 3h10v10H3z M6 6h4v4H6z M6 1v2 M10 1v2 M6 13v2 M10 13v2 M1 6h2 M1 10h2 M13 6h2 M13 10h2",
          lang: "M1.5 8a6.5 6.5 0 1 0 13 0a6.5 6.5 0 1 0-13 0 M1.5 8h13 M8 1.5c-4 3-4 10 0 13c4-3 4-10 0-13",
          cols: "M2 3h12v10H2z M2 6h12 M6 3v10 M10 3v10",
};
const ic = (name: string) => `<svg class="i" viewBox="0 0 16 16"><path d="${icons[name]}"/></svg>`;
const station = (kind: string) => {
  const band = { collect: "co", transform: "tr", serve: "sv" }[bandOf(kind as Kind)];
  return `<svg class="station ${band} tile" aria-hidden="true" viewBox="-7 -7 30 30"><use class="shape" href="#shape-${band}" x="-7" y="${band === "tr" ? -5.3 : -7}"/><use href="#kind-${kind}"/></svg>`;
};
const byId = (id: string) => document.getElementById(id)!;
const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

let open: (HTMLDivElement & { opener: HTMLElement }) | null = null;
export const menuOpen = () => !!open;

export function shut(restore = false) {
  if (!open) return;
  const { opener } = open;
  opener.setAttribute("aria-expanded", "false");
  open.remove();
  open = null;
  byId("menuHint").hidden = true;
  if (restore) opener.focus({ preventScroll: true });
}

/** [key, label, hint?, value?] */
export type Item = [string, string, (string | null)?, string?];

export function popup(opener: HTMLElement, x: number, y: number, groups: [string, Item[]][], chooseItem: (key: string) => void) {
  if (open?.opener === opener) return shut(true);
  shut();
  const actions = opener.id === "more" || opener.id === "gear";
  const list = document.createElement("div") as HTMLDivElement & { opener: HTMLElement };
  open = list;
  list.opener = opener;
  opener.setAttribute("aria-expanded", "true");
  list.className = actions ? "mn actions" : "mn";
  list.setAttribute("role", "menu");
  list.setAttribute("aria-label", actions ? t("stepMore") : t("addStep"));
  // Every text here is one of the page's sentences.
  list.innerHTML = groups.map(([title, items]) =>
    `<section role="group" aria-label="${title}">${items.map(([k, label, hint, value]) =>
      `<button role="menuitem" tabindex="-1" ${actions ? 'id="' + k + '"' : 'data-t="' + k + '" aria-describedby="hint-' + k + '"'}
              data-label="${label}" data-key="${k}">${actions ? ic(k) : station(k === "docsearch" ? "file" : k)}<span>${label}${hint ? '<small id="hint-' + k + '" hidden>' + hint + "</small>" : ""}</span>${value ? "<small>" + value + "</small>" : ""}</button>`
    ).join("")}</section>`
  ).join("");
  document.querySelector(".app")!.append(list);
        const hint = byId("menuHint");
        const left = () => clamp(actions ? x - list.offsetWidth : x, 8, innerWidth - list.offsetWidth - 8);
        const space = Math.max(left(), innerWidth - left() - list.offsetWidth);
        if (!actions && (space < 286 || matchMedia("(max-width:580px), (any-pointer:coarse), (hover:none)").matches)) {
          list.classList.add("inline");
          list.querySelectorAll("small").forEach((el) => (el.hidden = false));
        }
        if (actions && innerHeight - y > 100) list.style.maxHeight = innerHeight - y - 8 + "px";
        list.style.left = left() + "px";
        list.style.top = clamp(y, 8, innerHeight - list.offsetHeight - 8) + "px";

        const buttons = [...list.querySelectorAll<HTMLButtonElement>("button")];
        let active: HTMLButtonElement, prefix = "", typedAt = 0;
        function describe() {
          if (actions || list.classList.contains("inline") || !active) return;
          const box = list.getBoundingClientRect(), row = active.getBoundingClientRect();
          // An item with no help must not stand under the help of another.
          const help = active.querySelector("small");
          hint.hidden = !help || row.bottom <= box.top || row.top >= box.bottom;
          if (hint.hidden) return;
          hint.querySelector("b")!.textContent = active.dataset.label!;
          hint.querySelector("small")!.textContent = help!.textContent;
          hint.style.maxWidth = space - 18 + "px";
          const right = innerWidth - box.right;
          hint.style.left = (right >= hint.offsetWidth + 18 ? box.right + 10 : box.left - hint.offsetWidth - 10) + "px";
          hint.style.top = clamp(row.top - 6, 8, innerHeight - hint.offsetHeight - 8) + "px";
        }
        function highlight(button: HTMLButtonElement) {
          active?.classList.remove("active");
          active = button;
          active.classList.add("active");
          describe();
        }
        function focus(button: HTMLButtonElement) {
          button.focus({preventScroll:true});
          const top = button.offsetTop, bottom = top + button.offsetHeight;
          if (top < list.scrollTop + 6) list.scrollTop = top - 6;
          if (bottom > list.scrollTop + list.clientHeight - 6)
            list.scrollTop = bottom - list.clientHeight + 6;
          highlight(button);
        }
        for (const button of buttons) {
          if (!actions) button.setAttribute("aria-label", button.dataset.label!);
          button.onpointermove = e => {
            if (e.pointerType !== "touch" && button !== active) button.focus({preventScroll:true});
          };
          button.onfocus = () => highlight(button);
          button.onclick = () => {
            shut(true);
            chooseItem(button.dataset.key!);
          };
        }
        list.onscroll = describe;
        list.onkeydown = e => {
          e.stopPropagation();
          if (e.key === "Tab") return shut(true);
          if (e.key === "Escape") { e.preventDefault(); return shut(true); }
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); return active.click(); }
          const i = buttons.indexOf(active), count = buttons.length;
          let next: number | undefined = ({ArrowDown:i+1, ArrowUp:i-1, ArrowRight:i+1, ArrowLeft:i-1, Home:0, End:count-1} as Record<string, number>)[e.key];
          if (e.key.length === 1 && !e.altKey && !e.metaKey && !e.ctrlKey) {
            const now = performance.now(), key = e.key.toLowerCase();
            prefix = (now - typedAt < 750 ? prefix : "") + key;
            typedAt = now;
            const matches = (b: HTMLButtonElement) => b.dataset.label!.toLowerCase().startsWith(prefix);
            const ordered = buttons.slice(i+1).concat(buttons.slice(0,i+1));
            let found = ordered.find(matches);
            if (!found) { prefix = key; found = ordered.find(matches); }
            if (found) next = buttons.indexOf(found);
          }
          if (next != null) {
            e.preventDefault();
            focus(buttons[(next + count) % count]);
          }
        };
        focus(buttons[0]);
      }
document.addEventListener("pointerdown", (e) => {
  if (open && !open.contains(e.target as Node) && !open.opener.contains(e.target as Node)) shut();
}, true);
window.addEventListener("resize", () => shut());

export const commands: Record<string, () => void> = {};
/** The panel which starts document search registers here. */
export const docSearch: { open?: () => void } = {};
/** What may stand between a choice and the step it adds: the step frame. */
export const guard = { run: (proceed: () => void, _opener: HTMLElement | null) => proceed() };

// The first control which shows, and the new step where the panel has none.
export function focusNewStep(key: string | null) {
  const first = [...byId("ins").querySelectorAll<HTMLInputElement>("[data-c],select,.fs input,.fs textarea,.fs button")]
    .find((e) => e.checkVisibility({ visibilityProperty: true }) && !e.disabled && !(e.id === "placeStep" && e.value));
  (first || document.querySelector<HTMLElement>(`#cv [data-k="${CSS.escape(key || "")}"]`))?.focus({ preventScroll: true });
}

/** The add-step menu. x and y are client pixels. */
export function stepMenu(x: number, y: number, bands: Band[], choose: (kind: Kind) => void, opener: HTMLElement, place = "") {
  const groups: Record<Band, [string, string[]][]> = {
    collect: [[t("collect"), ["file", "db", "ice", "collect"]]],
    transform: [[t("cleanSteps"), ["cols", "filt", "dd", "chk"]], [t("combineSteps") + " · " + t("summariseSteps"), ["join", "union", "agg"]], [t("customSteps"), ["sql", "py"]], [t("searchSteps"), ["docsearch", "split", "embed"]]],
    serve: [[t("serve"), ["load"]]],
  };
  const titles: Record<string, string> = { docsearch: t("dsTitle"), file: t("filesTitle"), ice: t("iceTitle"), dd: t("removeDups"), embed: t("vectorise") };
  const hints: Record<string, string> = { docsearch: t("dsHint"), file: t("helpFileStep"), db: t("helpDbStep"), ice: t("helpIceStep"), filt: t("helpFilterStep"), cols: t("tidyHelp"), dd: t("helpDdStep"), chk: t("helpCheckStep"), join: t("helpJoinStep"), union: t("helpUnionStep"), agg: t("helpAggStep"), sql: t("helpSqlStep"), py: t("helpPyStep"), split: t("helpSplitStep"), embed: t("helpEmbedStep"), load: t("helpLoadStep") };
  const rows = bands.flatMap((b) => groups[b]).map(([title, kinds]): [string, Item[]] =>
    [title,
    // It starts a chain of its own, so no step offers it as its next.
    kinds.filter((k) => k !== "docsearch" || opener.classList.contains("lb"))
      .map((k) => [k, titles[k] || kindText(k as Kind)[1], hints[k]])]);
  popup(opener, x, y, rows, (key) => guard.run(() => {
    if (key === "docsearch") return docSearch.open?.();
    // Drawn at once: a focus given a frame later takes it back from what was chosen next.
    flushSync(() => { choose(key as Kind); redraw(); });
    focusNewStep(document.querySelector<HTMLElement>("#cv .n.s")?.dataset.k ?? null);
  }, opener));
  if (!place || !open) return;
  const head = Object.assign(document.createElement("p"), { className: "mnPlace", textContent: place });
  open.prepend(head);
  open.style.top = clamp(y, 8, innerHeight - open.offsetHeight - 8) + "px";
}

export function moreMenu(button: HTMLElement) {
  const r = button.getBoundingClientRect();
  popup(button, r.right, r.bottom + 6, [[t("stepMore"), [["tidy", t("tidy")]]]], (k) => {
    // Tidying is shown behind a wide code screen. The run history and the
    // change history have buttons of their own.
    closeWide();
    commands[k]?.();
  });
}
export function gearMenu(button: HTMLElement) {
  const r = button.getBoundingClientRect();
  popup(button, r.right, r.bottom + 6, [
    [t("settings"), [
      ...(has("jobs.edit") || has("connections.manage") ? [["connectionsButton", t("connectionsTab") + " · " + t("saveWhere")] as Item] : []),
      // The memory of this computer is set by its administrators.
      ...(has("admin") ? [["memoryButton", t("memoryPanel"), null, "…"] as Item] : []),
    ]],
    [t("languageLabel"), [["lang", t("languageLabel"), null, t("currentLanguage")]]],
  ].filter(([, items]) => items.length) as [string, Item[]][], (k) => commands[k]?.());
  const value = document.querySelector("#memoryButton small");
  if (value) request("budget", {}).then((r) => readData(r)).then((d) => {
    value.textContent = d.memory ? t("memEach", { memory: sharedSize(d.memory), jobs: num(d.at_once) }) : "—";
  }).catch(() => (value.textContent = "—"));
}
