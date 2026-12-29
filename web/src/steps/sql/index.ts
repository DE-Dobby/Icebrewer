import { registerStep } from "../../editor/registry";
import { later } from "../../editor/later";

registerStep("sql", {
  Panel: later("SqlStep"),
  fields: (_, n) => [{ at: '[data-c="0"]', label: n.c[0][0], empty: !n.c[0][1].trim() }],
});
