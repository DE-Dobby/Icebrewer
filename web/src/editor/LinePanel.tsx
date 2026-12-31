// The settings column while a line is chosen.
import { t } from "../core/i18n";
import { has } from "../core/can";
import { add, remove, state } from "../core/store";
import { B1 } from "../core/graph";
import { stepMenu } from "./menu";
import { useEditor } from "./useEditor";

/** The add-step menu of a line: the new step goes between its two ends. */
export function insertOn(index: number, x: number, y: number, opener: HTMLElement) {
  stepMenu(x, y, ["transform"], (kind) => {
    const [a, b] = state.E[index];
    add(kind, state.N[a].x, Math.max(B1 + 16, state.N[a].y + 120), a, { a, b, i: index });
  }, opener);
}

export function LinePanel({ index }: { index: number }) {
  const s = useEditor();
  const [from, to] = s.E[index];
  return (
    <div className="ih">
      <b>{s.N[from].n} → {s.N[to].n}</b><span className="sp"></span>
      {s.N[from].t === "chk" || !has("jobs.edit") ? null : (
        <button className="bt" id="bt" onClick={(e) => {
          const box = document.getElementById("vw")!.getBoundingClientRect();
          insertOn(index, box.left + box.width / 2, box.top + 80, e.currentTarget);
        }}>{t("beforeStep").replace("{name}", () => s.N[to].n)}</button>
      )}
      {has("jobs.edit") ? <button className="tx" id="del" onClick={remove}>{t("disconnect")}</button> : null}
    </div>
  );
}
