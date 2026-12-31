// The preview window is a part of its own, fetched when a preview is first
// asked for, or a moment before: as the pointer comes to its button.
import type { ComponentType } from "react";
import { partAsked, partOf } from "../core/part";
import { view } from "../flow/state";
import { useEditor } from "./useEditor";

export interface PreviewPart { PreviewWindow: ComponentType }

const part = partOf<PreviewPart>("editor-preview", "icebrewerPreview");
export const fetchPreview = () => void part.load().catch(() => {});
view.fetched = () => partAsked(part).then(() => true, () => false);

export function Preview() {
  useEditor();
  const found = part.here();
  return found ? <found.PreviewWindow /> : null;
}
