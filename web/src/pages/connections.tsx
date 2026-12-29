import "../ui/base.css";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { guardDoublePress, nameSilentServer, watchBars } from "../core/page.ts";
import "../ui/bar.css";
import { Part } from "../ui/Part.tsx";
import { Page } from "../connections/Page.tsx";
import { serverHeard, start } from "../connections/state.ts";
import "../connections/connections.css";

guardDoublePress();
nameSilentServer({ clear: serverHeard });
flushSync(() => createRoot(document.querySelector("main")!).render(<Part><Page /></Part>));
watchBars();
start();
