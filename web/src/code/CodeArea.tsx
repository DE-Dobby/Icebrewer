// The frame around a code field. The field itself is one text area which stays
// as it is, so typing, Korean input, selection and undo are the browser's own.
// In the wide view the same text is drawn in colour behind it, with line
// numbers. Only the lines in sight are drawn, so long code stays quick.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { opens, paintLine, type Language } from "./highlight";

export const LINE = 22, PAD = 12;

export function CodeArea({ text, language, wide, errorLine, children }: {
  text: string;
  language: Language;
  wide: boolean;
  errorLine?: number;
  /** The text area. */
  children: React.ReactNode;
}) {
  const box = useRef<HTMLSpanElement>(null);
  const [view, setView] = useState({ top: 0, left: 0, height: 0, caret: 0 });
  const lines = useMemo(() => (wide ? text.split("\n") : []), [text, wide]);
  const open = useMemo(() => opens(lines, language), [lines, language]);

  const read = () => {
    // Taking the area off the page takes the focus from it, when its box is gone.
    const field = box.current?.querySelector("textarea");
    if (!field) return;
    const caret = field.value.slice(0, field.selectionStart).split("\n").length;
    const next = { top: field.scrollTop, left: field.scrollLeft, height: field.clientHeight, caret: document.activeElement === field ? caret : 0 };
    setView((old) => (old.top === next.top && old.left === next.left && old.height === next.height && old.caret === next.caret ? old : next));
  };
  useEffect(() => {
    if (!wide) return;
    const field = box.current!.querySelector("textarea")!;
    const events = ["scroll", "input", "keyup", "pointerup", "focus", "blur", "select"];
    for (const name of events) field.addEventListener(name, read);
    document.addEventListener("selectionchange", read);
    const sizes = new ResizeObserver(read);
    sizes.observe(field);
    return () => {
      for (const name of events) field.removeEventListener(name, read);
      document.removeEventListener("selectionchange", read);
      sizes.disconnect();
    };
  }, [wide]);
  // Text put in by the page does not fire an event of its own.
  useLayoutEffect(() => {
    if (wide) read();
  }, [text, wide]);

  const first = Math.max(0, Math.floor((view.top - PAD) / LINE) - 2);
  const shown = lines.slice(first, first + Math.ceil((view.height || 600) / LINE) + 5);
  const shift = PAD + first * LINE - view.top;
  const digits = String(lines.length).length;
  return (
    <span ref={box} className={"codeArea " + language} style={wide ? ({ "--gutter": `calc(${Math.max(2, digits)}ch + 26px)` } as React.CSSProperties) : undefined}>
      {wide && (
        <span className="codeNumbers" aria-hidden="true">
          <span style={{ transform: `translateY(${shift}px)` }}>
            {shown.map((_, i) => (
              <span key={first + i} className={errorLine === first + i + 1 ? "bad" : view.caret === first + i + 1 ? "at" : undefined}>
                {first + i + 1}
              </span>
            ))}
          </span>
        </span>
      )}
      {wide && (
        <span className="codePaint" aria-hidden="true">
          <span style={{ transform: `translate(${-view.left}px,${shift}px)` }}>
            {shown.map((line, i) => (
              <span key={first + i} className={errorLine === first + i + 1 ? "bad" : view.caret === first + i + 1 ? "at" : undefined}>
                {/* A very long line is left in one colour. */}
                {line.length > 2000 ? line : paintLine(line, language, open[first + i]).parts.map(([kind, part], j) => (kind ? <span key={j} className={"c-" + kind}>{part}</span> : part))}
              </span>
            ))}
          </span>
        </span>
      )}
      {children}
    </span>
  );
}

/** Puts the caret on a line, counted from 1, and brings it into sight. */
export function showLine(field: HTMLTextAreaElement, line: number) {
  const lines = field.value.split("\n");
  if (!(line > 0 && line <= lines.length)) return;
  const start = lines.slice(0, line - 1).reduce((sum, l) => sum + l.length + 1, 0);
  field.focus();
  field.setSelectionRange(start, start + lines[line - 1].length);
  reveal(field);
}

/** Scrolls so that the caret's line is in sight, as after a change of size. */
export function reveal(field: HTMLTextAreaElement) {
  if (field.wrap !== "off") return;
  const line = field.value.slice(0, field.selectionStart).split("\n").length - 1;
  const at = PAD + line * LINE;
  if (at < field.scrollTop || at + LINE > field.scrollTop + field.clientHeight) field.scrollTop = Math.max(0, at - field.clientHeight / 2);
}

/** Text put in as typing does, so that undo takes it away again. */
export function insertText(field: HTMLTextAreaElement, text: string, start?: number, end?: number) {
  field.focus({ preventScroll: true });
  if (start !== undefined) field.setSelectionRange(start, end!);
  // An empty replacement is a removal.
  if (!document.execCommand(text ? "insertText" : "delete", false, text)) {
    field.setRangeText(text, field.selectionStart, field.selectionEnd, "end");
    field.dispatchEvent(new Event("input", { bubbles: true }));
  }
}

/** Where a list belongs: under the character at `at`, in pixels of `frame`. */
export function place(field: HTMLTextAreaElement, at: number, frame: HTMLElement) {
  const mirror = document.createElement("div"), style = getComputedStyle(field);
  for (const name of ["font", "letterSpacing", "padding", "border", "boxSizing", "tabSize", "lineHeight", "whiteSpace", "overflowWrap", "wordBreak"] as const)
    mirror.style[name] = style[name];
  const wraps = field.wrap !== "off";
  Object.assign(mirror.style, { position: "absolute", visibility: "hidden", top: "0", left: "0", width: field.clientWidth + "px" });
  if (wraps) Object.assign(mirror.style, { whiteSpace: "pre-wrap", overflowWrap: "break-word" });
  else mirror.style.whiteSpace = "pre";
  mirror.textContent = field.value.slice(0, at);
  const mark = document.createElement("span");
  mark.textContent = "\u200b";
  mirror.append(mark);
  frame.append(mirror);
  const found = { left: mark.offsetLeft, top: mark.offsetTop + parseFloat(style.lineHeight) };
  mirror.remove();
  const inside = field.getBoundingClientRect(), outside = frame.getBoundingClientRect();
  return {
    left: inside.left - outside.left + Math.max(0, found.left - field.scrollLeft),
    top: inside.top - outside.top + Math.min(field.clientHeight, Math.max(0, found.top - field.scrollTop)) + 4,
  };
}
