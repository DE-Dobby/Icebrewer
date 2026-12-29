// A port of the script of activation.html: a second press does not act again,
// and a stuck title bar is marked and keeps focused controls from under it.

// A fast load may finish, move a control or open a dialog between taps.
const actions = "#go,#goResume,#transformOnly,#verify,#flowHead,#flowAll,#flowAgain,#flowStop,#resumeRun,#restartRun,#preferResume,#confirmRestart,#loadNow,#repair,#rb,#exportTable,#del,#reviewed,#items button,#items .fix,#items .primary";
let last: { control: Element; time: number; x: number; y: number } | null = null;
function guard(e: any) {
  const control: Element | null = e.target.closest("button,a");
  if (e.type === "keydown") {
    if (!control || !e.repeat || !["Enter", " "].includes(e.key)) return;
  } else {
    if (e.type === "click" && !e.detail) return; // keyboard or scripted
    // Touch clicks can both have detail 1. A moved target also resets the
    // browser's count. Only guard the spot of the preceding action.
    const sameSpot = last && e.timeStamp - last.time < 450 &&
      Math.hypot(e.clientX - last.x, e.clientY - last.y) < 10;
    const displaced = sameSpot && (control !== last!.control || e.pointerType === "touch");
    if (!displaced && !(e.type === "click" && e.detail > 1 && control?.matches(actions + ",a"))) {
      if (e.type === "click") {
        last = control?.matches(actions) ? { control, time: e.timeStamp, x: e.clientX, y: e.clientY } : null;
      }
      return;
    }
  }
  e.preventDefault();
  e.stopImmediatePropagation();
}
for (const type of ["pointerdown", "click", "keydown"]) document.addEventListener(type, guard, true);

function fit(bar: HTMLElement) {
  const page = bar.dataset.bar === "page", box = page ? document.documentElement : bar.parentElement;
  if (!box) return;
  const sticky = getComputedStyle(bar).position === "sticky";
  box.style.scrollPaddingTop = sticky ? bar.offsetHeight + "px" : "";
  bar.toggleAttribute("data-scrolled", sticky && box.scrollTop > 0 && (!page || bar.getBoundingClientRect().top <= 0));
}
const bars = () => document.querySelectorAll<HTMLElement>("[data-bar]");
const all = () => bars().forEach(fit);
const sizes = new ResizeObserver((entries) => entries.forEach((entry) => fit(entry.target as HTMLElement)));
// A bar which is drawn later is watched too. Watching one again does nothing.
new MutationObserver(() => bars().forEach((bar) => sizes.observe(bar)))
  .observe(document.body, { childList: true, subtree: true });
document.addEventListener("scroll", all, true);
addEventListener("resize", all);
// A dialog just opened is not measured before the next frame. Tab can come first.
document.addEventListener("keydown", (e) => { if (e.key === "Tab") all(); }, true);
