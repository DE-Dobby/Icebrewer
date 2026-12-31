// The question before a run or a preview where Python is off, or code changed.
// The server asks it in place of an answer. The dialog is a part of its own
// (pages/python-ask.ts), fetched when it is first needed.
import { can, permissionName } from "./can.ts";
import { addStrings, t } from "./i18n.ts";
import { partAsked, partOf, partUpdated } from "./part.ts";

export type Asked = {
  enabled: boolean;
  interpreter: string;
  version: string;
  files: { path: string; lines: number; sha256: string; approved: boolean; jobs: string[] }[];
  problems: string[];
  packages: { name: string; installed: boolean; command?: string }[];
};
/** True where the person switched the code on, so that what was pressed goes on. */
export type Ask = (asked: Asked, words: typeof t) => Promise<boolean>;

const dialog = partOf<Ask>("python-ask", "icebrewerPython");

function part() {
  // The part brings its sentences to whatever stands here.
  const page = window as { icebrewerShared?: { i18n?: object } };
  (page.icebrewerShared ??= {}).i18n ??= { addStrings, t };
  // Each caller says the failure itself. Not a TypeError: those say that a run's
  // answer was lost, and nothing was sent.
  return partAsked(dialog, () => Error(t(partUpdated() ? "partUpdated" : "serverDown")));
}

export async function askPython(asked: Asked) {
  // Nobody is asked to switch on what they may not: the caller says why nothing started.
  if (!can("python", { op: "enable" }))
    throw Error(t("pyOffTitle") + " · " + t("needsPermission", { permission: permissionName("python.write") }));
  const on = await (await part())(asked, t);
  // What a page has kept about the switch is old now.
  if (on) window.dispatchEvent(new Event("icebrewer-python"));
  return on;
}
