import { registerStep } from "../../editor/registry";
import { SqlStep } from "./Panel";

registerStep("sql", {
  Panel: SqlStep,
  fields: (_, n) => [{ at: '[data-c="0"]', label: n.c[0][0], empty: !n.c[0][1].trim() }],
});
