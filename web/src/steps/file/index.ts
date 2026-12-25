import { registerStep } from "../../editor/registry";
import { FilePanel } from "./Panel";

export const registerFile = () => registerStep("file", { Panel: FilePanel });
