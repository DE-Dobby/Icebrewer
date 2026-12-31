// What the parts with the code panels and with the drawer take from the editor page, so that there
// is one of each. The build stops where the part needs a name which is not here.
import * as React from "react";
import * as ReactDom from "react-dom";
import * as ReactDomClient from "react-dom/client";
import * as client from "../api/client";
import { headers, readData as readAnswer, send, readPlain } from "../api/client";
import { setWaiting } from "../editor/ai";
import { AI_SIDE, openSide, sideChosen, useSide } from "../editor/side";
import { openSchedule } from "../editor/schedule";
import { timingOf } from "../schedule/timing";
import * as jsx from "react/jsx-runtime";
import { Station } from "../canvas/Station";
import { station } from "../canvas/cards";
import { CY, fromView, NH, NW, route, toView } from "../canvas/layout";
import { commands, guard, shut } from "../editor/menu";
import { can, has, jobAi, permissionName, useMe } from "../core/can";
import { codeFiles, forgetTyped, keepTyped, typedCode } from "../core/code-files";
import { codeFacts, gave, maxBack, replaceColumns } from "../core/feed";
import { figure, Empty } from "../core/figure";
import { loadsFrom } from "../core/fold";
import { drop, read, write } from "../core/kept-in-browser.ts";
import { arrange, edge, overlaps, positionRows, reach, unwired } from "../core/graph";
import { addStrings, fill, lang, t } from "../core/i18n";
import { notConnected, tablesForCheck } from "../core/loose";
import { forgetOwners, learnOwners, makesNew, takenTable } from "../core/owners";
import { bandOf, kindText, schema } from "../core/kinds";
import { editorRead, onStale, readData, request, repeatedKey } from "../core/server";
import { stepSignature, unfinishedBefore } from "../core/steps";
import { startRun, runDate } from "../core/run";
import { rowCount, numRows } from "../core/outcome";
import { chooseFile } from "../dialogs/browse/chooseFile";
import { add, checkpoint, dirty, edit, getVersion, link, on, opens, redraw, replaceGraph, serialize, state, stepId, subscribe, emit, graphKey, fitModes } from "../core/store";
import { composing, exactType, num, sqlBare, sqlName, typeName, sharedSize } from "../core/values";
import { ColumnsBelow, KnownLists } from "../dialogs/assist/ColumnsBelow";
import { ParentStep } from "../ui/ParentStep";
import { inDialog, Part } from "../ui/Part";
import { StepButton, StepFailure, StepNote } from "../ui/StepParts";
import { loadedText, loadModes, weekday } from "../core/runDateRules";

(window as { icebrewerShared?: object }).icebrewerShared = {
  React,
  ReactDom,
  ReactDomClient,
  client,
  api_client: { headers, readData, send, readPlain },
  editor_ai: { setWaiting },
  editor_side: { AI_SIDE, openSide, sideChosen, useSide },
  editor_schedule: { openSchedule },
  schedule_timing: { timingOf },
  jsx,
  i18n: { addStrings, fill, lang, t },
  canvas_Station: { Station },
  canvas_cards: { station },
  canvas_layout: { CY, fromView, NH, NW, route, toView },
  editor_menu: { commands, guard, shut },
  core_can: { can, has, jobAi, permissionName, useMe },
  core_code_files: { codeFiles, forgetTyped, keepTyped, typedCode },
  core_feed: { codeFacts, gave, maxBack, replaceColumns },
  core_figure: { figure, Empty },
  core_fold: { loadsFrom },
  core_kept_in_browser: { drop, read, write },
  core_graph: { arrange, edge, overlaps, positionRows, reach, unwired },
  core_kinds: { bandOf, kindText, schema },
  core_loose: { notConnected, tablesForCheck },
  core_owners: { forgetOwners, learnOwners, makesNew, takenTable },
  core_run: { startRun, runDate },
  core_server: { editorRead, onStale, readData, request, repeatedKey },
  core_steps: { stepSignature, unfinishedBefore },
  core_store: { add, checkpoint, dirty, edit, emit, getVersion, link, on, opens, redraw, replaceGraph, serialize, state, stepId, subscribe, graphKey, fitModes },
  core_values: { composing, exactType, num, sqlBare, sqlName, typeName, sharedSize },
  core_outcome: { rowCount, numRows },
  dialogs_browse_chooseFile: { chooseFile },
  dialogs_assist_ColumnsBelow: { ColumnsBelow, KnownLists },
  ui_Part: { inDialog, Part },
  ui_ParentStep: { ParentStep },
  ui_StepParts: { StepButton, StepFailure, StepNote },
  core_runDateRules: { loadedText, loadModes, weekday },
};
