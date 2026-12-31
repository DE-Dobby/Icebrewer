import { proposals } from "../../core/proposals";
import { registerStep } from "../../editor/registry";
import { box, finishHeader, headerProblem, headerRead } from "./header";
import { FilePanel } from "./Panel";

proposals.take = () => void (box.step && box.proposed && finishHeader("", box.step));
proposals.pending = () => !!(box.step && box.proposed);

export const registerFile = () => registerStep("file", { Panel: FilePanel, problem: headerProblem, ready: headerRead, finish: finishHeader, proposes: (n) => box.step === n && !!box.proposed });
