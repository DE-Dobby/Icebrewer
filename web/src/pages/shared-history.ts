// What the part with the change history takes from the editor page beyond
// shared-code.ts. It stands apart and is named after the history itself, so
// that the page runs its modules in the order it did.
import { lengthText } from "../core/incremental";
import { openGraph } from "../core/model";
import { discardEdits, page, save, unconfirmed } from "../core/session";
import { ask, post, Refused, writing } from "../history/api";
import { noteStatus } from "../history/held";
import { Part } from "../ui/Part";

Object.assign((window as unknown as { icebrewerShared: object }).icebrewerShared, {
  core_incremental: { lengthText },
  core_model: { openGraph },
  core_session: { discardEdits, page, save, unconfirmed },
  history_api: { ask, post, Refused, writing },
  history_held: { noteStatus },
  ui_Part: { Part },
});
