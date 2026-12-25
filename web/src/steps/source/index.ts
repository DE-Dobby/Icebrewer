import { registerStep } from "../../editor/registry";
import { DatabasePanel } from "./Database";
import { IcebergPanel } from "./Iceberg";

registerStep("db", { Panel: DatabasePanel });
registerStep("ice", { Panel: IcebergPanel });
