import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { guardDoublePress, nameSilentServer, watchBars } from "../core/page.ts";
import "../ui/base.css";
import "../ui/list.css";
import "../jobs/base.css";
import "../jobs/jobs.css";
import "../care/care.css";
import "../ui/bar.css";
import { inRed, Part } from "../ui/Part.tsx";
import { loadHeard } from "../care/load.ts";
import { Page } from "../care/Page.tsx";
import { serverHeard, start } from "../care/state.ts";

guardDoublePress();
nameSilentServer({ clear: (sentence) => {
  loadHeard(sentence);
  serverHeard(sentence);
} });
flushSync(() => createRoot(document.querySelector("main")!).render(<Part wrap={inRed}><Page /></Part>));
watchBars();
start();
