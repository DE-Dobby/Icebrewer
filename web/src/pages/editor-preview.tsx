// The preview window (see editor/preview.tsx).
import { PreviewWindow } from "../flow/Preview";
import type { PreviewPart } from "../editor/preview";
import "../styles/flow.css";

(window as { icebrewerPreview?: PreviewPart }).icebrewerPreview = { PreviewWindow };
