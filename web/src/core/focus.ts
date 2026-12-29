// A button which is switched off or hidden while its press is answered loses the
// focus, and the keyboard would start again at the top of the page.

/**
 * Give the focus back once the button can take it, or what has taken its place.
 * Not where the person has meanwhile pressed something or gone elsewhere.
 */
export function returnFocus(button: HTMLElement, instead?: string) {
  if (document.activeElement !== button) return;
  const usable = (e: HTMLElement) => !(e as HTMLButtonElement).disabled && e.getClientRects().length > 0 && getComputedStyle(e).visibility === "visible";
  const end = () => {
    seen.disconnect();
    removeEventListener("pointerdown", end, true);
    removeEventListener("keydown", end, true);
  };
  const look = () => {
    const at = document.activeElement;
    // A question which the press opens has the focus for a while.
    if (at && at !== document.body && at !== button && !(instead && at.matches(instead))) return void (at.closest("dialog") || end());
    if (!button.isConnected) return end();
    const to = usable(button) ? button : instead ? [...document.querySelectorAll<HTMLElement>(instead)].find(usable) : undefined;
    // Watched on: a button may be switched off again, as when its run then starts.
    if (at === document.body) to?.focus();
  };
  const seen = new MutationObserver(look);
  seen.observe(document.body, { subtree: true, childList: true, attributes: true });
  addEventListener("pointerdown", end, true);
  addEventListener("keydown", end, true);
}
