// A save makes the settings column inert, which drops the focus. It goes back
// to the same field of the same step, unless the person has moved on. A port of
// rememberField in index.html.
import { flushSync } from "react-dom";
import { page } from "../core/session";
import { redraw, state } from "../core/store";

page.rememberField = () => {
  const panel = () => document.getElementById("ins")!;
  const el = document.activeElement as HTMLInputElement;
  const nothing = () => {};
  // Save job is off while it saves, and the browser drops the focus of a button which is off.
  if (el.id === "save") return () => requestAnimationFrame(() => {
    if (document.activeElement === document.body && !document.querySelector("dialog[open]")) el.focus();
  });
  if (!panel().contains(el) || !el.matches("input,textarea,select,button")) return nothing;
  const attrs = [...el.attributes].filter((a) => a.name.startsWith("data-") || a.name === "id").map((a) => [a.name, a.value]);
  if (!attrs.length) return nothing;
  // Boolean markers such as data-right have empty values.
  const matching = () => [...panel().querySelectorAll<HTMLInputElement>(el.tagName)].filter((field) => attrs.every(([name, value]) => field.getAttribute(name) === value));
  const index = matching().indexOf(el);
  const key = state.sel, start = el.selectionStart, end = el.selectionEnd, direction = el.selectionDirection;
  // Read now: a field already taken out of the page has no scroll left.
  const top = el.scrollTop, left = el.scrollLeft;
  // The open list of CSV column types is drawn anew with the saved step.
  const types = () => document.getElementById("csvTypes") as HTMLDetailsElement | null;
  const csvColumn = () => document.getElementById("csvColumn") as HTMLInputElement;
  const column = types()?.open ? csvColumn().value : null;
  return () => {
    // Drawn at once: the column is inert until then.
    flushSync(redraw);
    if (state.sel !== key || document.activeElement !== document.body || document.querySelector("dialog[open]")) return;
    if (column !== null && types()) {
      types()!.open = true;
      // React hears a value only when it is set past its own setter.
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(csvColumn(), column);
      flushSync(() => csvColumn().dispatchEvent(new Event("input", { bubbles: true })));
    }
    const field = el.isConnected ? el : matching()[index];
    if (!field || field.disabled) return;
    field.focus({ preventScroll: true });
    if (start != null && field.selectionStart != null) field.setSelectionRange(start, end, direction!);
    field.scrollTop = top;
    field.scrollLeft = left;
  };
};
