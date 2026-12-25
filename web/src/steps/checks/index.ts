import { registerStep } from "../../editor/registry";
import { Checks } from "./Panel";
import { fields, problem } from "./state";

export const registerChecks = () => registerStep("chk", { Panel: Checks, fields, problem });
export { openSearch, reveal } from "./state";
