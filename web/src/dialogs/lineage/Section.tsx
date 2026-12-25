// Column lineage in the step's Result tab. A heading of the sample table asks
// for its column; the canvas is told which steps and lines to mark.
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { t } from "../../core/i18n";
import { readData, request } from "../../core/server";
import { file } from "../../core/session";
import { opens, state } from "../../core/store";
import { LineageBox, type View } from "./Lineage";
import { firstColumn, type Info, type Lineage } from "./logic";

/** The canvas sets this to mark the steps and lines of one column, or none. */
export const marks = { show: (_info: Info | null) => {} };

export function LineageSection({ step }: { step: string }) {
  const box = useRef<HTMLElement>(null);
  const [view, setView] = useState<View>({ state: "button" });
  const request_ = useRef(0);
  const load = async (column?: string) => {
    const id = ++request_.current;
    setView({ state: "ticket", text: t("lineTitle") + " …" });
    const current = () => id === request_.current && !!box.current?.isConnected;
    try {
      const response = await request("lineage", { steps: file.savedSteps, run_date: state.savedRunDate, job: state.job, revision: state.revision });
      const data = await readData<Lineage>(response);
      if (!current()) return;
      if (data.error) throw Error(data.error);
      const columns = data.steps[step];
      const chosen = firstColumn(column, columns);
      flushSync(() => setView({ state: "picked", data, columns, column: chosen }));
      marks.show(columns[chosen] ?? null);
      box.current!.querySelector("select")!.focus();
    } catch (e) {
      if (current()) setView({ state: "ticket", text: (e as Error).message, failedAt: opens.count });
    }
  };
  useEffect(() => {
    const panel = box.current!.closest("#ins")!;
    const trace = (e: Event) => {
      const button = (e.target as Element).closest("th .trace");
      if (button) void load(button.textContent!);
    };
    panel.addEventListener("click", trace);
    return () => {
      panel.removeEventListener("click", trace);
      request_.current++;
      marks.show(null);
    };
  }, [step]);
  // A failure stays until a card or a tab is opened, then the button is back.
  const spent = view.state === "ticket" && view.failedAt !== undefined && view.failedAt !== opens.count;
  return (
    <section id="lineage" ref={box}>
      <LineageBox
        view={spent ? { state: "button" } : view}
        names={(key) => state.N[key]?.n}
        load={() => void load()}
        pick={(column) => {
          if (view.state !== "picked") return;
          setView({ ...view, column });
          marks.show(view.columns[column] ?? null);
        }}
      />
    </section>
  );
}
