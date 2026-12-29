// What a page does without until it is first asked for is a part of its own.
// The panels of SQL and Python steps, with the wide code screen, completion and
// the words about functions, are a part of their own: a job without such a step
// does without them. It is fetched when the first such panel is opened. The drawer
// of files and tables is another part (canvas/FilesButton.tsx).
import type { ComponentType } from "react";
import { fetched } from "./fetched.tsx";
import type { PanelProps } from "./registry.ts";

export interface CodePart {
  SqlStep: ComponentType<PanelProps>;
  PythonStep: ComponentType<PanelProps>;
}

const useCode = fetched<CodePart>("editor-code", "icebrewerCode");

export function later(name: keyof CodePart) {
  return function Later(props: PanelProps) {
    const { part, waiting } = useCode();
    if (!part) return waiting;
    const Panel = part[name];
    return <Panel {...props} />;
  };
}
