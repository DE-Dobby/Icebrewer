import { registerStep } from "../../editor/registry";
import { Filter } from "./Panel";
import { problemFor } from "./state";

registerStep("filt", { Panel: Filter, problem: problemFor });
