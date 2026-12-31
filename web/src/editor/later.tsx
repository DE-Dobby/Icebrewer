// What a page does without until it is first asked for is a part of its own.
// The panels of SQL and Python steps, with the wide code screen, completion and
// the words about functions, are a part of their own: a job without such a step
// does without them. It is fetched when the first such panel is opened. The drawer
// of files and tables is another part (canvas/FilesButton.tsx).
import type { ComponentType } from "react";
import { fetched } from "./fetched.tsx";
import type { PanelProps } from "./registry.ts";
import type { QuestionProps } from "../steps/collect/NewTables.tsx";

export interface CodePart {
  SqlStep: ComponentType<PanelProps>;
  PythonStep: ComponentType<PanelProps>;
  Question: ComponentType<QuestionProps>;
}

const useCode = fetched<CodePart>("editor-code", "icebrewerCode");
/** For code which was typed before the page was left: it is this part which saves it. */
export const loadCode = useCode.load;

export function later(name: "SqlStep" | "PythonStep") {
  return function Later(props: PanelProps) {
    const { part, waiting } = useCode();
    if (!part) return waiting;
    const Panel = part[name];
    return <Panel {...props} />;
  };
}

/** The question before a run of a collect step, in the dialog which asks it. */
export function LaterQuestion(props: QuestionProps) {
  const { part, waiting } = useCode();
  return part ? <part.Question {...props} /> : waiting;
}
