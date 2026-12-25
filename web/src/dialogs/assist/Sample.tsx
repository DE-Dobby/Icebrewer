// The button beside the step's name which shows its sample rows wide.
import { useEffect, useRef, useState } from "react";
import { createPortal, flushSync } from "react-dom";
import { t } from "../../core/i18n";
import { editorRead } from "../../core/server";
import { serialize } from "../../core/store";
import type { Step } from "../../core/types";
import { nameMap, num } from "../../core/values";
import { height, pinned, type Row } from "./logic";
import { Drawer, type Grip } from "./Views";

export type SampleProps = {
  step: string; n: Step; rows: Row[];
  /** null is a snapshot whose rows the table does not count. */
  total: number | null | undefined;
  types?: Record<string, string>;
};

// A height chosen earlier stays for the next step.
let chosen = 45;

export function ExpandSample({ step, n, rows, total, types }: SampleProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [tall, setTall] = useState(chosen);
  // Read for these rows only: another step or a new run has others.
  const [read, setFound] = useState<{ rows: Row[]; types: Record<string, string> }>();
  const found = read?.rows === rows ? read.types : undefined;
  const dialog = useRef<HTMLDialogElement>(null);
  const columns = Object.keys(rows[0] || {});

  // The list ends on a whole row.
  const fit = () => {
    const wide = dialog.current?.querySelector<HTMLElement>("#wideRows");
    if (!dialog.current?.open || !wide) return;
    wide.style.maxHeight = "";
    const first = wide.querySelector("tbody tr");
    if (!first) return;
    const row = first.getBoundingClientRect().height;
    const head = wide.querySelector("thead")!.getBoundingClientRect().height;
    if (row > 0 && wide.clientHeight >= head + row)
      wide.style.maxHeight = Math.ceil(head + Math.floor((wide.clientHeight - head + 0.5) / row) * row) + "px";
  };
  useEffect(() => {
    if (open) fit();
  });
  useEffect(() => {
    if (!open) return;
    const watch = new ResizeObserver(fit);
    watch.observe(dialog.current!);
    return () => watch.disconnect();
  }, [open]);

  const show = async () => {
    flushSync(() => {
      setSearch("");
      setOpen(true);
    });
    dialog.current!.showModal();
    fit();
    dialog.current!.querySelector<HTMLInputElement>("#columnSearch")!.focus();
    if (!types && !found) {
      const info = await editorRead("schema", { steps: serialize(), key: step }).catch(() => null);
      if (info?.columns) setFound({ rows, types: nameMap<string>(info.columns.map((c: { name: string; type: string }) => [c.name, c.type])) });
    }
  };
  const resize = (value: number) => {
    chosen = height(value);
    setTall(chosen);
  };
  const grip: Grip = {
    down: (e) => e.currentTarget.setPointerCapture(e.pointerId),
    move: (e) => {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) resize(100 - (e.clientY * 100) / innerHeight);
    },
    key: (e) => {
      if (!["ArrowUp", "ArrowDown"].includes(e.key)) return;
      e.preventDefault();
      resize(tall + (e.key === "ArrowUp" ? 5 : -5));
    },
  };
  const first = n.t === "load" ? n.c[2][1]?.split(",")[0].trim() : undefined;
  return (
    <>
      <button id="expandSample" className="bt" onClick={() => void show()}>
        {t("expandSample")}
      </button>
      {createPortal(
        <dialog id="drawer" aria-labelledby="drawerName" ref={dialog} style={{ height: tall + "vh" }} onClose={() => setOpen(false)}>
          <Drawer
            view={{
              name: n.n,
              summary: total === null ? "" : t("showingRows", { shown: num(rows.length), total: num(total ?? rows.length) }),
              columns,
              pin: pinned(columns, first),
              search,
              rows: open ? rows : [],
              types: types || found,
              height: tall,
            }}
            grip={grip}
            search={setSearch}
            close={() => dialog.current!.close()}
          />
        </dialog>,
        document.querySelector(".app") ?? document.body,
      )}
    </>
  );
}
