import { registerStep } from "../../editor/registry";
import { box, finishHeader, headerProblem, headerRead } from "./header";
import { FilePanel } from "./Panel";

export const registerFile = () => registerStep("file", { Panel: FilePanel, problem: headerProblem, ready: headerRead, finish: finishHeader, proposes: (n) => box.step === n && !!box.proposed });
