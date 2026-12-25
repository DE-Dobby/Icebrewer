import { registerStep } from "../../editor/registry";
import { EmbedPanel } from "./Embed";
import { SplitPanel } from "./Split";

registerStep("split", { Panel: SplitPanel });
registerStep("embed", { Panel: EmbedPanel });
