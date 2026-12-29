// What the parts with the code panels and with the drawer take from the editor page, so that there
// is one of each. The build stops where the part needs a name which is not here.
import * as React from "react";
import * as ReactDom from "react-dom";
import * as jsx from "react/jsx-runtime";
import { Station } from "../canvas/Station";
import { station } from "../canvas/cards";
import { CY, fromView, NW, route, toView } from "../canvas/layout";
import { guard, shut } from "../editor/menu";
import { codeFiles } from "../core/code-files";
import { figure } from "../core/figure";
import { arrange, positionRows, reach } from "../core/graph";
import { addStrings, fill, lang, t } from "../core/i18n";
import { bandOf, kindText, schema } from "../core/kinds";
import { editorRead, onStale, readData, request } from "../core/server";
import { stepSignature, unfinishedBefore } from "../core/steps";
import { add, dirty, edit, link, opens, redraw, serialize, state, stepId, emit } from "../core/store";
import { composing, exactType, num, sqlBare, sqlName, typeName } from "../core/values";
import { ColumnsBelow, KnownLists } from "../dialogs/assist/ColumnsBelow";
import { ParentStep } from "../ui/ParentStep";
import { StepButton, StepFailure, StepNote } from "../ui/StepParts";

(window as { icebrewerShared?: object }).icebrewerShared = {
  React,
  ReactDom,
  jsx,
  i18n: { addStrings, fill, lang, t },
  canvas_Station: { Station },
  canvas_cards: { station },
  canvas_layout: { CY, fromView, NW, route, toView },
  editor_menu: { guard, shut },
  core_code_files: { codeFiles },
  core_figure: { figure },
  core_graph: { arrange, positionRows, reach },
  core_kinds: { bandOf, kindText, schema },
  core_server: { editorRead, onStale, readData, request },
  core_steps: { stepSignature, unfinishedBefore },
  core_store: { add, dirty, edit, emit, link, opens, redraw, serialize, state, stepId },
  core_values: { composing, exactType, num, sqlBare, sqlName, typeName },
  dialogs_assist_ColumnsBelow: { ColumnsBelow, KnownLists },
  ui_ParentStep: { ParentStep },
  ui_StepParts: { StepButton, StepFailure, StepNote },
};
