import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import "../ui/base.css";
import "../ui/list.css";
import { me } from "../core/can.ts";
import { Part } from "../ui/Part.tsx";
import { Signin } from "../access/Signin.tsx";
import "../access/menu.css";
import "../access/access.css";

flushSync(() => createRoot(document.querySelector("main")!).render(<Part><Signin me={me()} /></Part>));
