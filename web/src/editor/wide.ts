// "Scroll sideways" over a wide table of the settings column. A port of
// markWide of studio.html.
import { t } from "../core/i18n";

const sizes = new WeakMap<Element, ResizeObserver>();

function markWide() {
  const panel = document.getElementById("ins")!;
  // React removes a table without its hint, which the old page's redraw took along.
  for (const hint of panel.querySelectorAll(".moreHint"))
    if (!hint.nextElementSibling?.matches(".sc:has(>table)")) hint.remove();
  for (const box of panel.querySelectorAll<HTMLElement>(".sc")) {
    const table = box.querySelector(":scope>table");
    if (!table) continue;
    let hint = box.previousElementSibling as HTMLElement | null;
    if (!hint?.classList.contains("moreHint")) {
      hint = document.createElement("p");
      hint.className = "moreHint";
      hint.hidden = true;
      hint.textContent = t("moreColumns") + " →";
      box.before(hint);
    }
    if (!sizes.has(table)) {
      box.onscroll = markWide;
      const observer = new ResizeObserver(markWide);
      observer.observe(box);
      observer.observe(table);
      sizes.set(table, observer);
    }
    const wide = box.scrollWidth > box.clientWidth + 1;
    const more = wide && box.scrollLeft + box.clientWidth < box.scrollWidth - 1;
    box.classList.toggle("more", more);
    // Only when it changes: the field marks watch `hidden`, and would paint for ever.
    if (hint.hidden === wide) hint.hidden = !wide;
    // Keep its height at the right end, so the table does not jump while scrolling.
    hint.style.visibility = more ? "" : "hidden";
  }
}

/** Call once, after the page is drawn. */
export const watchWideTables = () =>
  new MutationObserver(markWide).observe(document.getElementById("ins")!, { childList: true, subtree: true });
