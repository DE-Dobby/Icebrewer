// What the part with the change history takes from the editor page beyond
// shared-code.ts. It stands apart and is named after the history itself, so
// that the page runs its modules in the order it did.
import { can, has, jobAi, permissionName, useMe } from "../core/can";
import { lengthText, markText } from "../core/incremental";
import { openGraph } from "../core/model";
import { discardEdits, page, save, unconfirmed, reviewed, taken, loadWords, jobPath, openConnections } from "../core/session";
import { ask, post, Refused, writing } from "../history/api";
import { noteStatus } from "../history/held";
import { Part } from "../ui/Part";
import { took } from "../core/took";
import { fileNotes, warningText, condWords, joinedWords, tidyWords } from "../canvas/words";
import { Details } from "../editor/details";
import { DupAdd, resultParts } from "../editor/Result";
import { repair } from "../editor/RunViews";
import { useEditor } from "../editor/useEditor";
import { calculate, closed, flow, groups, HEAD, lastRun, offers, ran, show, sourceOf, stepOf, stop, rowsOf, seenOf } from "../flow/state";
import { ruleLabel, frameCheck } from "../core/checks";
import { Said } from "../steps/source/Incremental";

Object.assign((window as unknown as { icebrewerShared: object }).icebrewerShared, {
  core_can: { can, has, jobAi, permissionName, useMe },
  core_incremental: { lengthText, markText },
  core_model: { openGraph },
  core_session: { discardEdits, page, save, unconfirmed, reviewed, taken, loadWords, jobPath, openConnections },
  history_api: { ask, post, Refused, writing },
  history_held: { noteStatus },
  core_took: { took },
  canvas_words: { fileNotes, warningText, condWords, joinedWords, tidyWords },
  editor_details: { Details },
  editor_Result: { DupAdd, resultParts },
  editor_RunViews: { repair },
  editor_useEditor: { useEditor },
  flow_state: { calculate, closed, flow, groups, HEAD, lastRun, offers, ran, show, sourceOf, stepOf, stop, rowsOf, seenOf },
  core_checks: { ruleLabel, frameCheck },
  steps_source_Incremental: { Said },
  ui_Part: { Part },
});
