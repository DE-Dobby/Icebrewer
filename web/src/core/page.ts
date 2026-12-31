// What every page does, as activation.html does it for the pages in HTML.
import { t } from "./i18n.ts";
import { can } from "./can.ts";
import { followRole } from "../ui/rail.ts";

/** The browser's own "Failed to fetch" says neither what happened nor what
 * helps. A page shows the sentence where it shows any error; clear is for a page
 * with one place for it. The next request sent after the lost one which gets
 * through takes it away, but not when the lost one was what the reader asked for:
 * a check which runs by itself right after must not hide that nothing was done.
 * An answer to an earlier request says nothing about the server since.
 * A page which asks nothing by itself would keep the sentence for good, so the
 * server is asked every few seconds while the sentence stands. */
export function nameSilentServer({
  clear = (_sentence: string) => {},
  asked = () => false,
}: { clear?: (sentence: string) => void; asked?: () => boolean } = {}) {
  const send = window.fetch.bind(window);
  let said = "", sent = 0, lost = 0;
  let probe: ReturnType<typeof setTimeout> | undefined;
  const look = () => {
    clearTimeout(probe);
    probe = setTimeout(() => {
      asking(can("busy") ? "/busy" : "/me", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
    }, 3000);
  };
  const asking: typeof fetch = async (input, options) => {
    const number = ++sent;
    let response;
    try {
      response = await send(input, options);
    } catch (e) {
      if ((e as Error).name !== "TypeError") throw e;
      const sentence = t("serverDown");
      said = asked() ? "" : sentence;
      lost = Math.max(lost, number);
      if (said) look();
      throw new TypeError(sentence);
    }
    if (said && number > lost) {
      clear(said);
      said = "";
    }
    return response;
  };
  window.fetch = asking;
}

/** A fast load may finish, move a control or open a dialog between taps. */
export function guardDoublePress() {
  const actions =
    "#go,#goResume,#transformOnly,#verify,#flowHead,#flowAll,#flowAgain,#flowStop,#resumeRun,#restartRun,#preferResume,#confirmRestart,#loadNow,#repair,#rb,#exportTable,#del,#reviewed,#items button,#items .fix,#items .primary";
  let last: { control: Element; time: number; x: number; y: number; row?: string; top: number; bottom: number } | null = null;
  function guard(e: Event) {
    const event = e as PointerEvent & KeyboardEvent;
    const control = (event.target as Element).closest("button,a");
    if (event.type === "keydown") {
      if (!control || !event.repeat || !["Enter", " "].includes(event.key)) return;
    } else {
      if (event.type === "click" && !event.detail) return; // keyboard or scripted
      // Touch clicks can both have detail 1. A moved target also resets the
      // browser's count. Only guard the spot of the preceding action. A mouse
      // hardly moves in a double click: farther away the next button is meant,
      // which may have come close, as in a list whose rows move up.
      const reach = event.pointerType === "mouse" ? 5 : 10;
      const sameSpot =
        last && event.timeStamp - last.time < 450 && Math.hypot(event.clientX - last.x, event.clientY - last.y) < reach;
      // Another row under the pointer was meant where the page was scrolled to
      // it. One which came there by itself was not.
      const box = control?.closest<HTMLElement>("#items tr[data-id]"),
        row = box?.dataset.id,
        spot = event.clientY + scrollY;
      const scrolledTo = last?.row && row && row !== last.row && (spot < last.top || spot > last.bottom);
      const displaced = sameSpot && !scrolledTo && (control !== last!.control || event.pointerType === "touch");
      if (!displaced && !(event.type === "click" && event.detail > 1 && !scrolledTo && control?.matches(actions + ",a"))) {
        if (event.type === "click") {
          const at = box?.getBoundingClientRect();
          last = control?.matches(actions)
            ? {
                control, time: event.timeStamp, x: event.clientX, y: event.clientY,
                row, top: (at?.top ?? 0) + scrollY, bottom: (at?.bottom ?? 0) + scrollY,
              }
            : null;
        }
        return;
      }
    }
    e.preventDefault();
    e.stopImmediatePropagation();
  }
  for (const type of ["pointerdown", "click", "keydown"]) document.addEventListener(type, guard, true);
}

/** Marks a stuck bar, and keeps focused controls from scrolling in underneath it. */
export function watchBars() {
  followRole();
  function fit(bar: HTMLElement) {
    const page = bar.dataset.bar === "page",
      box = page ? document.documentElement : bar.parentElement;
    if (!box) return;
    const sticky = getComputedStyle(bar).position === "sticky";
    box.style.scrollPaddingTop = sticky ? bar.offsetHeight + "px" : "";
    bar.toggleAttribute(
      "data-scrolled",
      sticky && box.scrollTop > 0 && (!page || bar.getBoundingClientRect().top <= 0),
    );
  }
  const bars = () => document.querySelectorAll<HTMLElement>("[data-bar]");
  const all = () => bars().forEach(fit);
  const sizes = new ResizeObserver(entries => entries.forEach(entry => fit(entry.target as HTMLElement)));
  bars().forEach(bar => sizes.observe(bar));
  document.addEventListener("scroll", all, true);
  addEventListener("resize", all);
  // A dialog just opened is not measured before the next frame. Tab can come first.
  document.addEventListener(
    "keydown",
    e => {
      if (e.key === "Tab") all();
    },
    true,
  );
}
