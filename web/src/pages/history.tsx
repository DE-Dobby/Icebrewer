import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { guardDoublePress, nameSilentServer, watchBars } from "../core/page.ts";
import "../ui/base.css";
import "../ui/list.css";
import "../runs-history/history.css";
import "../ui/bar.css";
import { inRed, Part } from "../ui/Part.tsx";
import { Page } from "../runs-history/Page.tsx";
import { serverHeard, start } from "../runs-history/state.ts";

guardDoublePress();
nameSilentServer({ clear: serverHeard });
flushSync(() => createRoot(document.querySelector("main")!).render(<Part wrap={inRed}><Page /></Part>));
watchBars();
start();
