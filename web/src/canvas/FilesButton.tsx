// The button of the drawer of files and tables. The drawer is a part of its own
// (drawer/Drawer.tsx), fetched when it is first opened.
import { useRef, useState, type ComponentType } from "react";
import { t } from "../core/i18n.ts";
import { fetched } from "../editor/fetched.tsx";
import type { View } from "./view.ts";

export interface DrawerProps { view: View; off: boolean; close: () => void }
export interface DrawerPart { Drawer: ComponentType<DrawerProps> }

const useDrawer = fetched<DrawerPart>("editor-files", "icebrewerFiles");

function Fetched(props: DrawerProps) {
  const { part, waiting } = useDrawer();
  return part ? <part.Drawer {...props} /> : waiting;
}

export function FilesButton({ view, off }: { view: View; off: boolean }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const close = () => {
    setOpen(false);
    button.current!.focus();
  };
  return (
    <>
      <button ref={button} type="button" id="filesButton" aria-expanded={open} aria-controls="filesDrawer" onClick={() => setOpen(!open)}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" /></svg>
        {t("filesTables")}
        <span aria-hidden="true">{open ? "‹" : "›"}</span>
      </button>
      {open && (
        <div id="filesDrawer" role="region" aria-label={t("filesTables")} onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          e.stopPropagation();
          close();
        }}>
          <Fetched view={view} off={off} close={close} />
        </div>
      )}
    </>
  );
}
