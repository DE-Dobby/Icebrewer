import { useLayoutEffect, useRef } from "react";
import { fill, t } from "../../core/i18n";
import { blockChoice, blockRows, toggleBlock } from "./model";
import type { ViewProps } from "./types";

export function Docx({ outline, choice, change, num }: ViewProps<"docx">) {
  const chosen = new Set(choice?.blocks || []), here = new Set(outline.blocks.map((b) => b.id));
  const gone = [...chosen].filter((id) => !here.has(id));
  const list = useRef<HTMLDivElement>(null);
  const focus = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (focus.current !== null)
      list.current!.querySelector<HTMLInputElement>(`input[data-id="${CSS.escape(focus.current)}"]`)?.focus();
    focus.current = null;
  });
  return (
    <>
      <p className="ptNote">{t("ptWordNote")}</p>
      <div>
        {gone.length ? (
          <>
            <p className="ptWarn">{fill(t("ptGoneBlocks"), { n: num(gone.length) })}</p>
            <button type="button" onClick={() => change(blockChoice(new Set([...chosen].filter((id) => here.has(id)))))}>
              {t("ptForget")}
            </button>
          </>
        ) : null}
      </div>
      {/* Nothing chosen reads everything, so nothing looks left out. */}
      <div className={"ptBlocks" + (choice ? " some" : "")} ref={list}>
        {blockRows(outline.blocks, chosen).map(({ block, taken, on }) => (
          <label
            key={block.id}
            className={"ptBlock" + (on ? " on" : "")}
            style={block.type === "heading" ? { paddingLeft: 10 + (block.level - 1) * 14 + "px" } : undefined}
          >
            <input
              type="checkbox"
              checked={on}
              disabled={taken}
              title={taken ? t("ptUnderHeading") : ""}
              data-id={block.id}
              onChange={(e) => {
                focus.current = block.id;
                change(blockChoice(toggleBlock(outline.blocks, chosen, block, e.target.checked)));
              }}
            />
            {block.type === "table" ? (
              <span>
                <b>{t("ptTable")}</b>
                <table>
                  {/* No tbody: the old page had none. */}
                  {block.rows.slice(0, 8).map((r, i) => (
                    <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>
                  ))}
                </table>
                {block.rows.length > 8 ? "…" : ""}
              </span>
            ) : block.type === "heading" ? (
              <b>{block.text}</b>
            ) : (
              <span>{block.text}</span>
            )}
          </label>
        ))}
      </div>
    </>
  );
}
