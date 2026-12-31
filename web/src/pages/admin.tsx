import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { guardDoublePress, nameSilentServer, watchBars } from "../core/page.ts";
import "../ui/base.css";
import "../ui/list.css";
import { Admin } from "../access/Admin.tsx";
import "../access/menu.css";
import "../access/access.css";

guardDoublePress();
nameSilentServer();
const main = document.querySelector("main")!;
main.className = "acMain";
flushSync(() => createRoot(main).render(<Admin />));
watchBars();
