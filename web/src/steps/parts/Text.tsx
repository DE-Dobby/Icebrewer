import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import { segments, selectedPart, spanOf, type TextPart } from "./model";
import type { ViewProps } from "./types";

export function Text({ outline, choice, change }: ViewProps<"text">) {
  const parts = choice?.parts || [];
  const set = (list: TextPart[]) => change(list.length ? { parts: list } : null);
  const area = useRef<HTMLDivElement>(null);
  const heads = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState(false);
  const focus = useRef<string | null>(null);
  // An input method's composition cannot be refused: the text is drawn anew after one.
  const [drawn, setDrawn] = useState(0);

  const picked = () => {
    const selection = getSelection()!, box = area.current!;
    if (!selection.rangeCount) return null;
    const range = selection.getRangeAt(0);
    if (!box.contains(range.startContainer) || !box.contains(range.endContainer)) return null;
    const lead = range.cloneRange();
    lead.selectNodeContents(box);
    lead.setEnd(range.startContainer, range.startOffset);
    const text = range.toString();
    return text.trim() ? selectedPart(outline.text, lead.toString().length, text) : null;
  };

  useEffect(() => {
    const box = area.current!;
    const refuse = (e: Event) => e.preventDefault();
    const types = ["beforeinput", "paste", "drop", "cut", "dragstart"];
    types.forEach((type) => box.addEventListener(type, refuse));
    const redrawn = () => setDrawn((count) => count + 1);
    box.addEventListener("compositionend", redrawn);
    if (drawn) box.focus({ preventScroll: true });
    const watch = () => setSelected(!!picked());
    document.addEventListener("selectionchange", watch);
    return () => {
      types.forEach((type) => box.removeEventListener(type, refuse));
      box.removeEventListener("compositionend", redrawn);
      document.removeEventListener("selectionchange", watch);
    };
  }, [drawn]);
  useLayoutEffect(() => {
    if (focus.current !== null)
      heads.current?.querySelector<HTMLInputElement>(`input[data-path="${CSS.escape(focus.current)}"]`)?.focus();
    focus.current = null;
  });

  const cut = segments(outline.text, outline.headings, parts);
  return (
    <>
      <p className="ptNote">{t("ptDragNote")}</p>
      {/* Editable only so that a keyboard can select in it; nothing can change it. */}
      <div
        key={drawn}
        className="ptText"
        ref={area}
        role="textbox"
        aria-multiline="true"
        aria-readonly="true"
        aria-label={t("ptFileText")}
        contentEditable
        suppressContentEditableWarning
        spellCheck={false}
        inputMode="none"
      >
        {cut.map((s, i) => (s.mark ? <mark key={i}>{s.text}</mark> : s.text))}
      </div>
      <div className="ptBar">
        <button
          type="button"
          disabled={!selected}
          // A press on the button must not take the selection away first.
          onPointerDown={(e) => e.preventDefault()}
          onClick={() => {
            const part = picked();
            if (part) set([...parts, part]);
          }}
        >
          {t("ptAddText")}
        </button>
      </div>
      <ul className="ptChosen">
        {parts.map((part, i) => {
          const name = part.heading ?? part.text!.replace(/\s+/g, " ");
          return (
            <li key={i}>
              <span title={name}>{(spanOf(outline.text, outline.headings, part) ? "" : t("ptNotFound") + " ") + name}</span>
              <button type="button" aria-label={fill(t("ptRemovePart"), { part: name.slice(0, 60) })} onClick={() => set(parts.filter((_, j) => j !== i))}>
                ✕
              </button>
            </li>
          );
        })}
      </ul>
      {outline.headings.length ? (
        <>
          <p className="ptNote">{t("ptByHeading")}</p>
          <div className="ptHeads" ref={heads}>
            {outline.headings.map((h) => (
              <label className="ptCheck" key={h.path}>
                <input
                  type="checkbox"
                  checked={parts.some((p) => p.heading === h.path)}
                  data-path={h.path}
                  onChange={(e) => {
                    focus.current = h.path;
                    set(e.target.checked ? [...parts, { heading: h.path }] : parts.filter((p) => p.heading !== h.path));
                  }}
                />
                <span>{h.path}</span>
              </label>
            ))}
          </div>
        </>
      ) : null}
    </>
  );
}
