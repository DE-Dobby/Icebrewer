import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import type { PartsApi } from "./api";
import { dragBox, followEvery, keyBox, pageBoxes, setBoxes, type Box, type Choice } from "./model";
import type { ViewProps } from "./types";

export function Pdf({ outline, choice, change, cleared, num, path, api }: ViewProps<"pdf"> & { path: string; api: PartsApi }) {
  const [view, setView] = useState(() => ({ page: 1, perPage: !!choice?.pages?.[1], cleared }));
  const { page } = view;
  let { perPage } = view;
  // Cleared: every page follows again, unless the page has boxes of its own.
  if (view.cleared !== cleared) {
    perPage = !!choice?.pages?.[page];
    setView({ page, perPage, cleared });
  }
  const own = choice?.pages?.[page];
  const boxes = pageBoxes(choice, page, perPage);
  const [w, h] = outline.size;

  // The pointer and keys act on what is chosen now, not on what was drawn.
  const now = useRef(choice);
  now.current = choice;
  const set = (list: Box[], at = perPage) => {
    const next = setBoxes(now.current, page, at, list);
    now.current = next;
    change(next);
  };

  const sheet = useRef<HTMLDivElement>(null);
  const picture = useRef<HTMLDivElement>(null);
  const number = useRef<HTMLInputElement>(null);
  const add = useRef<HTMLButtonElement>(null);
  const same = useRef<HTMLButtonElement>(null);
  const focus = useRef<(() => void) | null>(null);
  const boxAt = (i: number) => sheet.current!.querySelector<HTMLElement>(`.ptBox[data-i="${i}"]`);
  const focusBox = (i: number) => (focus.current = () => boxAt(i)?.focus({ preventScroll: true }));
  useLayoutEffect(() => {
    focus.current?.();
    focus.current = null;
  });

  const go = (to: number) => {
    const next = Math.min(outline.pages, Math.max(1, Math.trunc(to) || 1));
    setView({ page: next, perPage: !!now.current?.pages?.[next] || perPage, cleared });
    if (number.current) number.current.value = String(next);
  };
  const goNow = useRef(go);
  goNow.current = go;
  useLayoutEffect(() => {
    number.current!.value = String(page);
  }, [page]);
  useEffect(() => {
    const input = number.current!;
    const changed = () => goNow.current(Number(input.value));
    input.addEventListener("change", changed);
    return () => input.removeEventListener("change", changed);
  }, []);

  // Only the page in sight is drawn, so a long file stays quick.
  useEffect(() => {
    let gone = false;
    const holder = picture.current!, frame = sheet.current!;
    // Pages of one file may differ in shape.
    const shape = (width: number, height: number) => {
      frame.style.aspectRatio = `${width}/${height}`;
      frame.style.maxWidth = `calc(48vh * ${width / height})`;
    };
    holder.replaceChildren();
    const width = Math.round(Math.min(2000, Math.max(100, (frame.clientWidth || 700) * devicePixelRatio)));
    api.page(path, page, width).then(
      (canvas) => {
        if (gone) return;
        shape(canvas.width, canvas.height);
        holder.replaceChildren(canvas);
      },
      (error) => {
        if (!gone) holder.replaceChildren(Object.assign(document.createElement("p"), { className: "ptWarn", textContent: error.message }));
      },
    );
    return () => void (gone = true);
  }, [page]);
  useLayoutEffect(() => {
    sheet.current!.style.aspectRatio = `${w}/${h}`;
    // Whole page in sight: never taller than most of the window.
    sheet.current!.style.maxWidth = `calc(48vh * ${w / h})`;
  }, []);

  // Mouse, pen and touch alike: draw on the page, move a box, pull a corner.
  const down = (event: React.PointerEvent) => {
    if (event.button) return;
    event.preventDefault();
    const frame = sheet.current!.getBoundingClientRect();
    const share = (v: number) => Math.min(1, Math.max(0, v));
    const at = (e: { clientX: number; clientY: number }) =>
      [share((e.clientX - frame.left) / frame.width), share((e.clientY - frame.top) / frame.height)] as const;
    const target = event.target as HTMLElement;
    const [x0, y0] = at(event), hit = target.closest<HTMLElement>(".ptBox"), corner = target.dataset.c;
    const before = boxes.map((x) => [...x] as Box);
    const index = hit ? +hit.dataset.i! : perPage ? before.length : 0;
    const start = hit ? before[index] : null;
    let moved = false;
    const move = (e: PointerEvent) => {
      const [x, y] = at(e);
      if (!moved && Math.hypot((x - x0) * frame.width, (y - y0) * frame.height) < 4) return;
      moved = true;
      const box = dragBox(start, corner, x0, y0, x, y);
      if (!box) return;
      const list = perPage ? before.map((x) => [...x] as Box) : [];
      list[perPage ? index : 0] = box;
      set(list);
    };
    const up = () => {
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      removeEventListener("pointercancel", up);
      if (moved) boxAt(perPage ? index : 0)?.focus({ preventScroll: true });
      else hit?.focus({ preventScroll: true });
    };
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
    addEventListener("pointercancel", up);
  };

  const key = (i: number) => (event: React.KeyboardEvent) => {
    const list = boxes.map((x) => [...x] as Box);
    if (event.key === "Delete" || event.key === "Backspace") {
      event.preventDefault();
      list.splice(i, 1);
      set(list);
      focus.current = () => add.current!.focus();
      return;
    }
    const moved = keyBox(list[i], event.key, event.shiftKey, event.altKey);
    if (!moved) return;
    event.preventDefault();
    list[i] = moved;
    set(list);
    focusBox(i);
  };

  // Changing the way of drawing changes nothing that was chosen.
  const mode = (each: boolean) => setView({ page, perPage: each, cleared });
  const state = own === undefined ? "" : !perPage ? t("ptOwnBoxes") : own.length ? "" : t("ptLeftOut");
  const marked = Object.keys(choice?.pages || {}).map(Number);

  return (
    <>
      <div className="ptSeg">
        <button type="button" ref={same} aria-pressed={!perPage} onClick={() => mode(false)}>{t("ptEveryPage")}</button>
        <button type="button" aria-pressed={perPage} onClick={() => mode(true)}>{t("ptThisPage")}</button>
      </div>
      <p className="ptNote">{perPage ? t("ptThisPageNote") : t("ptEveryPageNote")}</p>
      <p className="ptWarn" hidden={!state}>{state}</p>
      <div className="ptPage" ref={sheet} onPointerDown={down}>
        <div className="ptPicture" ref={picture} />
        {boxes.map(([l, top, r, b], i) => (
          <div
            key={i}
            className="ptBox"
            tabIndex={0}
            role="group"
            aria-label={fill(t("ptBoxName"), {
              n: i + 1, l: Math.round(l * 100), t: Math.round(top * 100), r: Math.round(r * 100), b: Math.round(b * 100),
            })}
            data-i={i}
            style={{ left: l * 100 + "%", top: top * 100 + "%", width: (r - l) * 100 + "%", height: (b - top) * 100 + "%" }}
            onKeyDown={key(i)}
          >
            <i data-c="nw" />
            <i data-c="ne" />
            <i data-c="sw" />
            <i data-c="se" />
          </div>
        ))}
      </div>
      <div className="ptBar">
        <button
          type="button"
          ref={add}
          onClick={() => {
            const list = perPage ? boxes.map((x) => [...x] as Box) : [];
            list.push([0.1, 0.1, 0.9, 0.9]);
            set(list);
            focusBox(pageBoxes(now.current, page, perPage).length - 1);
          }}
        >
          {t("ptAddBox")}
        </button>
        <button type="button" disabled={!boxes.length} onClick={() => set(boxes.slice(0, -1))}>{t("ptRemoveBox")}</button>
        <button
          type="button"
          hidden={own === undefined}
          onClick={() => {
            change(followEvery(choice as Choice, page));
            focus.current = () => same.current!.focus();
          }}
        >
          {t("ptFollow")}
        </button>
      </div>
      <div className="ptBar">
        <button type="button" disabled={page <= 1} onClick={() => go(page - 1)}>{t("ptPrev")}</button>
        <input type="number" min={1} max={outline.pages} aria-label={t("ptPageNumber")} ref={number} />
        <span>{fill(t("ptOfPages"), { n: num(outline.pages) })}</span>
        <button type="button" disabled={page >= outline.pages} onClick={() => go(page + 1)}>{t("ptNext")}</button>
      </div>
      <p className="ptNote">
        {marked.length ? fill(t("ptPagesWithBox"), { pages: marked.slice(0, 40).join(", ") + (marked.length > 40 ? " …" : "") }) : ""}
      </p>
    </>
  );
}
