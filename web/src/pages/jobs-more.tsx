// The dialogs and the rarer actions of the jobs page (see jobs/more.ts).
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { openMemory } from "../dialogs/memory/Memory.tsx";
import { inRed, Part } from "../ui/Part.tsx";
import { look as lookRange, start as startRange } from "../ui/range.ts";
import { RangeDialog } from "../ui/RangeViews.tsx";
import { RunDateDialog } from "../ui/RunDateDialog.tsx";
import { askDate, makeExample, openWhenSuggested, resume, runAll, suggest } from "../jobs/actions.ts";
import { NoticesDialog, openNotices } from "../jobs/NoticesDialog.tsx";
import { repeatsAgreed } from "../ui/start.ts";
import type { More } from "../jobs/more.ts";

const host = document.body.appendChild(document.createElement("div"));
flushSync(() =>
  createRoot(host).render(
    <>
      <Part wrap={inRed}><RunDateDialog /></Part>
      <Part wrap={inRed}><RangeDialog /></Part>
      <Part wrap={inRed}><NoticesDialog /></Part>
    </>,
  ),
);
(window as { icebrewerMore?: More }).icebrewerMore = { openMemory, startRange, lookRange, askDate, runAll, resume, makeExample, suggest, openWhenSuggested, repeatsAgreed, openNotices };
