import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { guardDoublePress, nameSilentServer, watchBars } from "../core/page.ts";
import "../jobs/base.css";
import "../jobs/jobs.css";
import "../ui/bar.css";
import { inRed, Part } from "../ui/Part.tsx";
import { Page } from "../jobs/Page.tsx";
import { serverHeard, start } from "../jobs/state.ts";

guardDoublePress();
nameSilentServer(serverHeard);
flushSync(() => createRoot(document.querySelector("main")!).render(<Part wrap={inRed}><Page /></Part>));
watchBars();
start();
