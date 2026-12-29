import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { guardDoublePress, nameSilentServer, watchBars } from "../core/page.ts";
import "../ui/base.css";
import "../ui/list.css";
import "../jobs/base.css";
import "../jobs/jobs.css";
import "../ui/bar.css";
import { inRed, Part } from "../ui/Part.tsx";
import { Page } from "../jobs/Page.tsx";
import * as React from "react";
import * as ReactDom from "react-dom";
import * as ReactDomClient from "react-dom/client";
import * as jsx from "react/jsx-runtime";
import * as client from "../api/client.ts";
import * as i18n from "../core/i18n.ts";
import { askMemory } from "../jobs/more.ts";
import { serverHeard, start } from "../jobs/state.ts";

// What the part which holds the dialogs shares with the page.
(window as { icebrewerShared?: object }).icebrewerShared = { React, ReactDom, ReactDomClient, jsx, client, i18n };
guardDoublePress();
nameSilentServer(serverHeard);
flushSync(() => createRoot(document.querySelector("main")!).render(<Part wrap={inRed}><Page /></Part>));
watchBars();
start();
askMemory();
