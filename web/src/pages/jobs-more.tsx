// The dialogs of the jobs page (see jobs/more.ts).
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { openMemory } from "../dialogs/memory/Memory.tsx";
import { inRed, Part } from "../ui/Part.tsx";
import { look as lookRange, start as startRange } from "../ui/range.ts";
import { RangeDialog } from "../ui/RangeViews.tsx";
import { rdAsk, RunDateDialog } from "../ui/RunDateDialog.tsx";
import type { More } from "../jobs/more.ts";

const host = document.body.appendChild(document.createElement("div"));
flushSync(() =>
  createRoot(host).render(
    <>
      <Part wrap={inRed}><RunDateDialog /></Part>
      <Part wrap={inRed}><RangeDialog /></Part>
    </>,
  ),
);
(window as { icebrewerMore?: More }).icebrewerMore = { rdAsk, openMemory, startRange, lookRange };
