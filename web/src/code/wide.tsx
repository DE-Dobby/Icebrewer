// The wide code screen: it covers the work screen below the top bar and beside
// the rail. The settings panel stays the same elements, only laid out anew.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Station } from "../canvas/Station";
import { station } from "../canvas/cards";
import { t } from "../core/i18n";
import { bandOf } from "../core/kinds";
import { state } from "../core/store";
import { num } from "../core/values";
import type { Step } from "../core/types";

const BAND = { collect: "co", transform: "tr", serve: "sv" } as const;

/** Keeps the screen's edges where the top bar ends and the rail ends. */
export function useWideFrame(box: React.RefObject<HTMLElement | null>, big: boolean) {
  useLayoutEffect(() => {
    if (!big) return;
    const fit = () => {
      const rail = document.getElementById("rail")?.getBoundingClientRect();
      const top = document.querySelector(".top")?.getBoundingClientRect();
      // The top bar and the rail stay in use. The page keeps the edges too, for
      // what is said over the screen.
      const edges = { "--codeTop": Math.max(0, top?.bottom ?? 0) + "px", "--codeLeft": (rail && rail.height > rail.width ? rail.right : 0) + "px" };
      for (const [name, value] of Object.entries(edges)) {
        box.current!.style.setProperty(name, value);
        document.documentElement.style.setProperty(name, value);
      }
    };
    fit();
    addEventListener("resize", fit);
    const bar = document.querySelector(".top");
    const watch = new ResizeObserver(fit);
    if (bar) watch.observe(bar);
    return () => {
      removeEventListener("resize", fit);
      watch.disconnect();
    };
  }, [big]);
}

/** Tab stays inside the wide screen until it is closed. */
export function keepTab(e: React.KeyboardEvent, box: HTMLElement) {
  if (e.key !== "Tab" || e.defaultPrevented) return;
  const items = [...box.querySelectorAll<HTMLElement>("button,input,select,textarea,summary,[tabindex]")].filter((item) => !(item as HTMLButtonElement).disabled && item.offsetParent !== null);
  const edge = e.shiftKey ? items[0] : items.at(-1);
  if (document.activeElement === edge) {
    e.preventDefault();
    (e.shiftKey ? items.at(-1)! : items[0]).focus();
  }
}

/** Where the step stands: what leads to it and what it leads to. */
export function Strip({ step, failedLine, rows, children }: {
  step: string;
  /** Where the last try of this step stopped. */
  failedLine?: number;
  /** How many rows the result on this screen has. */
  rows?: number;
  children: React.ReactNode;
}) {
  // Up to two steps before and two after, each as far out as its longest way.
  const around = (back: 0 | 1) => {
    const far = new Map<string, number>();
    const walk = (key: string, at: number) => {
      for (const e of state.E)
        if (e[back] === key) {
          const next = e[back ? 0 : 1];
          if ((far.get(next) ?? 0) < at) far.set(next, at);
          if (at < 2) walk(next, at + 1);
        }
    };
    walk(step, 1);
    return [1, 2].map((at) => [...far.keys()].filter((key) => far.get(key) === at));
  };
  const columns = [...around(1).reverse(), [step], ...around(0)].filter((keys) => keys.length);
  const column = new Map(columns.flatMap((keys, i) => keys.map((key) => [key, i] as const)));
  const edges = state.E.filter(([a, b]) => column.get(a)! < column.get(b)!);
  // Under each step, what is known of it: a failure, or else how many rows it gave.
  // The last run never reached it.
  const idle = (key: string) => state.S[key] === "blocked" || state.S[key] === "skipped";
  const card = (key: string, n: Step, now = false) => {
    const failed = (now && failedLine !== undefined) || state.S[key] === "failed";
    const ranAt = (n.record as { python?: { line?: number } } | undefined)?.python?.line;
    const line = now && failedLine !== undefined ? failedLine : state.S[key] === "failed" ? ranAt : undefined;
    const said = line !== undefined ? t("codeLineFailed", { line })
      : failed ? t("failed")
      : idle(key) ? t("codeNotRun")
      : now && rows !== undefined ? t("sqlStepRows", { rows: num(rows) })
      : n.r;
    return (
      <span key={key} data-step={key} className={"codeCard" + (now ? " now" : "") + (failed ? " bad" : idle(key) ? " idle" : "")} aria-current={now || undefined}>
        <Station {...station(BAND[bandOf(n.t)], n.t, "new")} />
        <span>
          {n.n}
          {said && <small>{said}</small>}
        </span>
      </span>
    );
  };
  // The lines are drawn where the cards came to stand.
  const flow = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState<{ d: string; idle: boolean }[]>([]);
  const draw = () => {
    const frame = flow.current!, from = frame.getBoundingClientRect();
    const shape = (key: string) => {
      const box = frame.querySelector(`[data-step="${CSS.escape(key)}"] .station`)!.getBoundingClientRect();
      const x = box.x - from.x + frame.scrollLeft, y = box.y - from.y + frame.scrollTop + box.height / 2;
      return { left: x, right: x + box.width, y };
    };
    const next = edges.map(([a, b]) => {
      const out = shape(a), to = shape(b), mid = (out.right + to.left) / 2;
      return { d: `M${out.right} ${out.y}C${mid} ${out.y} ${mid} ${to.y} ${to.left} ${to.y}`, idle: idle(b) };
    });
    setLines((old) => (JSON.stringify(old) === JSON.stringify(next) ? old : next));
  };
  useLayoutEffect(draw);
  useEffect(() => {
    const watch = new ResizeObserver(() => draw());
    watch.observe(flow.current!);
    return () => watch.disconnect();
  });
  return (
    <div className="codeStrip">
      <div ref={flow} className="codeFlow" aria-label={t("codeFlow")}>
        <svg className="codeLines" width="1" height="1" aria-hidden="true">
          {lines.map((line, i) => <path key={i} d={line.d} className={line.idle ? "idle" : undefined} />)}
        </svg>
        {columns.map((keys) => (
          <span key={keys.join()} className="codeGroup">{keys.map((key) => card(key, state.N[key], key === step))}</span>
        ))}
      </div>
      {children}
    </div>
  );
}
