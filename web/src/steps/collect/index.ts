import { registerStep } from "../../editor/registry";
import { later } from "../../editor/later";

registerStep("collect", {
  Panel: later("PythonStep"),
  fields: (_, n) => [{ at: '[data-c="0"]', label: n.c[0][0], empty: !n.c[0][1].trim() }],
});
