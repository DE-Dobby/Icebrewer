// The path field with its Browse button. Wrap the field's label in it.
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { t } from "../../core/i18n";
import { endTyping } from "../../core/store";
import { composing } from "../../core/values";
import { chooseFile } from "./chooseFile";

// Fill the path as one undoable edit, with the same effects as typing it. A
// range is set, so that React sees the value as typed.
function put(field: HTMLInputElement, value: string) {
  endTyping();
  field.setRangeText(value, 0, field.value.length, "end");
  field.dispatchEvent(new Event("input", { bubbles: true }));
  endTyping();
  field.focus();
}

/** `children` is the label with the path's input; `suggestions` fill the menu of an empty field. */
export function PathPick({ suggestions, children }: { suggestions: string[]; children: React.ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const field = () => box.current!.querySelector("input")!;
  const list = useRef("");
  const items = () => [...box.current!.querySelectorAll<HTMLButtonElement>("#pathMenu button")];
  // Chrome does not reliably open a datalist on an empty field, so the same
  // suggestions stand here until something is typed.
  useEffect(() => {
    const input = field();
    list.current ||= input.getAttribute("list") || "";
    if (input.value) input.setAttribute("list", list.current);
    else input.removeAttribute("list");
  });
  const show = () => {
    if (!field().value && suggestions.length) flushSync(() => setOpen(true));
  };
  return (
    <div
      className="pathPick"
      ref={box}
      onClick={(e) => e.target === field() && show()}
      onInput={() => setOpen(false)}
      onBlur={(e) => !box.current!.contains(e.relatedTarget) && setOpen(false)}
      onKeyDown={(e) => {
        if (composing(e.nativeEvent)) return;
        const at = items().indexOf(document.activeElement as HTMLButtonElement);
        if (e.key === "Escape" && open) {
          e.preventDefault();
          e.stopPropagation();
          setOpen(false);
          field().focus();
        } else if (e.key === "ArrowDown" && (e.target === field() || at >= 0) && !field().value) {
          e.preventDefault();
          if (!open) show();
          items()[Math.min(at + 1, items().length - 1)]?.focus();
        } else if (e.key === "ArrowUp" && at >= 0) {
          e.preventDefault();
          if (at) items()[at - 1].focus();
          else field().focus();
        }
      }}
    >
      <div className="pathRow">
        {children}
        <button type="button" className="bt" id="browseFiles" onClick={() => chooseFile(field().value, (value) => put(field(), value))}>
          {t("browse")}
        </button>
      </div>
      <small className="fieldError" id="hint0" />
      {/* Keep focus in the field while a suggestion is clicked. */}
      <div id="pathMenu" role="group" aria-label={t("browseSuggestions")} hidden={!open} onPointerDown={(e) => e.preventDefault()}>
        {open && suggestions.map((value) => (
          <button
            key={value}
            type="button"
            onClick={() => {
              put(field(), value);
              setOpen(false);
            }}
          >
            {value}
          </button>
        ))}
      </div>
    </div>
  );
}
