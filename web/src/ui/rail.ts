// The rail follows the role while the page is open. The server draws it with the
// screens this person may not open hidden.
import { mayOpen, me, onMe } from "../core/can.ts";

const SCREENS = ["/jobs", "/care", "/history", "/connections", "/admin"] as const;

function draw() {
  for (const link of document.querySelectorAll<HTMLAnchorElement>("#rail a[href]")) {
    const to = link.getAttribute("href")!;
    const screen = SCREENS.find((path) => path === to);
    if (link.classList.contains("home")) link.href = SCREENS.find((path) => mayOpen(path)) ?? "/jobs";
    else if (screen) link.hidden = !mayOpen(screen);
  }
}

export function followRole() {
  if (!me() || !document.getElementById("rail")) return;
  draw();
  onMe(() => {
    draw();
    // Its address now shows the page which says so. The editor stays: it holds work.
    const here = SCREENS.find((path) => path === location.pathname);
    if (!here) return;
    if (mayOpen(here)) document.getElementById("roleLost")?.remove();
    // Unless somebody typed there (access/bars.ts).
    else if (!(window as { icebrewerKeeps?: () => boolean }).icebrewerKeeps?.()) location.reload();
  });
}
