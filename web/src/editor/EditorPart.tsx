// A part of the editor. A failed one is tried again after an edit, an undo, or
// another step, line or tab is chosen.
import type { ReactNode } from "react";
import { history, opens } from "../core/store";
import { Part } from "../ui/Part";
import { useEditor } from "./useEditor";

export function EditorPart({ children, again }: { children: ReactNode; again?: unknown }) {
  const s = useEditor();
  const at = [s.sel, s.es, s.tab, opens.count, history.present].join("\n");
  return <Part resetKey={again === undefined ? at : again}>{children}</Part>;
}
