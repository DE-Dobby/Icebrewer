import { useLayoutEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import { pressBox, slideChoice } from "./model";
import type { ViewProps } from "./types";

export function Pptx({ outline, choice, change, num }: ViewProps<"pptx">) {
  const [current, setCurrent] = useState(outline.slides[0]?.id);
  const [w, h] = outline.size;
  const slides = choice?.slides || {};
  const gone = Object.keys(slides).filter((id) => !outline.slides.some((s) => s.id === id));
  const slide = outline.slides.find((s) => s.id === current)!;
  const on = !!slides[current], without = slides[current]?.without || [];
  const set = (next: Record<string, { without: string[] }>) => change(slideChoice(next, choice));
  const head = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const focus = useRef<(() => void) | null>(null);
  useLayoutEffect(() => {
    focus.current?.();
    focus.current = null;
  });
  useLayoutEffect(() => {
    stage.current!.style.aspectRatio = `${w}/${h}`;
    stage.current!.style.maxWidth = `calc(50vh * ${w / h})`;
  }, []);
  return (
    <>
      <p className="ptNote">{t("ptSlideNote")}</p>
      <div>
        {gone.length ? (
          <>
            <p className="ptWarn">{fill(t("ptGoneSlides"), { n: num(gone.length) })}</p>
            <button type="button" onClick={() => set(Object.fromEntries(Object.entries(slides).filter(([id]) => !gone.includes(id))))}>
              {t("ptForget")}
            </button>
          </>
        ) : null}
      </div>
      <div className="ptSlides" role="group" aria-label={t("ptSlides")}>
        {outline.slides.map((s) => (
          <button
            key={s.id}
            type="button"
            className={slides[s.id] ? "on" : ""}
            aria-current={s.id === current}
            aria-label={fill(slides[s.id] ? t("ptSlideOn") : t("ptSlideOff"), { n: s.number })}
            onClick={() => setCurrent(s.id)}
          >
            {s.number + (slides[s.id] ? " ✓" : "")}
          </button>
        ))}
      </div>
      <div className="ptBar" ref={head}>
        <label className="ptCheck">
          <input
            type="checkbox"
            checked={on}
            onChange={(e) => {
              const next = { ...slides };
              if (e.target.checked) next[current] = { without: [] };
              else delete next[current];
              focus.current = () => head.current!.querySelector("input")!.focus();
              set(next);
            }}
          />
          <span>{slide && fill(t("ptReadSlide"), { n: slide.number })}</span>
        </label>
        <button type="button" onClick={() => set(Object.fromEntries(outline.slides.map((s) => [s.id, slides[s.id] || { without: [] }])))}>
          {t("ptAllSlides")}
        </button>
      </div>
      <div className="ptSlide" ref={stage}>
        {slide?.boxes.map((box) => (
          <button
            key={box.id}
            type="button"
            aria-pressed={on && !without.includes(box.id)}
            title={box.text}
            data-id={box.id}
            style={{ left: (box.x / w) * 100 + "%", top: (box.y / h) * 100 + "%", width: (box.w / w) * 100 + "%", height: (box.h / h) * 100 + "%" }}
            onClick={() => {
              focus.current = () => stage.current!.querySelector<HTMLElement>(`[data-id="${CSS.escape(box.id)}"]`)?.focus();
              set({ ...slides, [current]: pressBox(slide, slides[current], box.id) });
            }}
          >
            {box.text}
          </button>
        ))}
      </div>
      <p className="ptNotes" hidden={!slide?.notes}>{slide?.notes ? fill(t("ptNotesAre"), { notes: slide.notes }) : ""}</p>
      <label className="ptCheck">
        <input
          type="checkbox"
          disabled={!choice}
          checked={choice?.notes ?? true}
          onChange={(e) => change({ ...choice, notes: e.target.checked })}
        />
        <span>{t("ptWithNotes")}</span>
      </label>
    </>
  );
}
