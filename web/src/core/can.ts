// Who is signed in and what they may do. The server puts the person into the
// page; without sign-in the block is absent and everything is allowed. The
// server alone refuses: this only keeps from the screen what it would refuse.
//
// The block itself holds the person, so that a page and the parts it fetches
// later read one and the same. With the person come the rules of
// permissions.json, which a page without sign-in does without.
import { useSyncExternalStore } from "react";
import { t } from "./i18n.ts";
import type { Key } from "./i18n.ts";

type List = typeof import("../../../icebrewer/permissions.json");
export type Operation = keyof List["operations"];
export type Permission =
  | "jobs.view" | "jobs.run" | "jobs.edit" | "python.write" | "ai.use"
  | "tables.view" | "tables.download" | "tables.maintain" | "connections.manage" | "audit.view";

export interface Me {
  signIn: boolean;
  name: string;
  role: string | null;
  /** Of a role somebody made; a built-in one is named by its id. */
  roleName: string | null;
  permissions: Permission[];
  admin: boolean;
  company: boolean;
  mustChange: boolean;
  waiting: boolean;
  admins: string[];
  view?: "denied" | "waiting" | "password" | null;
  needs?: string;
  /** The first screen this person may open, on a page which refuses one. */
  home?: string | null;
  rules: { needs: Record<string, string[]>; operations: Record<Operation, Rule>; pages: Record<keyof List["pages"], Rule> };
}

type Rule =
  | string
  | string[]
  | { any: string[] }
  | { by: string; default?: string; cases: Record<string, Rule> }
  | { if: string; then: Rule; else: Rule }
  | { special: string };

const block = () => (typeof document === "undefined" ? null : document.getElementById("me"));

let held = "", parsed: Me | null = null;
export function me(): Me | null {
  const text = block()?.textContent ?? "";
  if (text !== held) {
    held = text;
    parsed = text ? (JSON.parse(text) as Me) : null;
  }
  return parsed;
}

const holds = (who: Me, name: string) => (name === "admin" ? who.admin : who.permissions.includes(name as Permission));

type Body = Record<string, unknown>;

function fits(who: Me, rule: Rule, body: Body | undefined): boolean {
  if (typeof rule === "string") return rule === "open" || rule === "self";
  if (Array.isArray(rule)) return rule.every((name) => holds(who, name));
  if ("any" in rule) return rule.any.some((name) => holds(who, name));
  if ("if" in rule) return fits(who, body?.[rule.if] !== undefined ? rule.then : rule.else, body);
  if ("by" in rule) {
    const value = body?.[rule.by] ?? rule.default;
    return typeof value === "string" && Object.hasOwn(rule.cases, value) && fits(who, rule.cases[value]!, body);
  }
  // Without a body the question is about what is registered already.
  if (rule.special === "start") return holds(who, "jobs.run") && (body?.filename === undefined || holds(who, "jobs.edit"));
  if (rule.special === "range_start")
    return holds(who, "jobs.run") && (!body || typeof body.job === "string" || holds(who, "jobs.edit"));
  if (rule.special === "schedule_save") {
    const changes = body?.changes;
    const names = typeof changes === "object" && changes !== null ? Object.keys(changes) : [];
    const careOnly = names.length === 1 && names[0] === "maintain" && body!.text === undefined;
    return holds(who, "jobs.edit") && (careOnly || holds(who, "jobs.run")) && (!names.includes("maintain") || holds(who, "tables.maintain"));
  }
  if (rule.special === "append-risk")
    return holds(who, body?.registered && body.filename === undefined ? "jobs.run" : "jobs.edit");
  return false;
}

/** Whether the server would take this request. */
export function can(operation: Operation, body?: Body) {
  const who = me();
  return !who || fits(who, who.rules.operations[operation], body);
}

/** Whether the server has its job AI on, which it says in the page. A test
 * without a page has it all. */
export const jobAi = () => typeof document === "undefined" || typeof document.querySelector !== "function" || !!document.querySelector("meta[name=icebrewer-job-ai]");

/** Whether this person has the tick, or "admin" for what only that role does. */
export function has(permission: Permission | "admin") {
  if (permission === "ai.use" && !jobAi()) return false;
  const who = me();
  return !who || holds(who, permission);
}

export function mayOpen(path: keyof List["pages"]) {
  const who = me();
  return !who || fits(who, who.rules.pages[path], undefined);
}

/** A permission in the words of the roles screen. */
const names: Record<string, Key> = {
  "jobs.view": "permJobsView",
  "jobs.run": "permJobsRun",
  "jobs.edit": "permJobsEdit",
  "python.write": "permPythonWrite",
  "ai.use": "permAiUse",
  "tables.view": "permTablesView",
  "tables.download": "permTablesDownload",
  "tables.maintain": "permTablesMaintain",
  "connections.manage": "permConnectionsManage",
  "audit.view": "permAuditView",
  admin: "roleAdmin",
};
export function permissionName(permission: string) {
  const key = names[permission];
  return key ? t(key) : permission;
}

/** For a button which stays on the screen: off, saying what it needs. Spread it
 * after the button's own disabled and title. */
export function gate(operation: Operation, body?: Body): { disabled?: true; title?: string } {
  if (can(operation, body)) return {};
  const rule = me()!.rules.operations[operation];
  const listed = Array.isArray(rule) ? rule : [];
  const missing = listed.find((name) => !has(name as Permission)) ?? listed[0];
  return { disabled: true, title: missing ? t("needsPermission", { permission: permissionName(missing) }) : t("notAllowed") };
}

/** With what a tick needs switched on. */
export function closed(ticks: Iterable<string>, needs: Record<string, string[]> = me()!.rules.needs) {
  const found = new Set<string>();
  const add = (name: string) => {
    if (found.has(name)) return;
    found.add(name);
    needs[name]?.forEach(add);
  };
  for (const name of ticks) add(name);
  return found;
}

const CHANGED = "icebrewer-me";
export function onMe(listener: () => void) {
  addEventListener(CHANGED, listener);
  return () => removeEventListener(CHANGED, listener);
}

/** The person, drawn anew when the role changes. */
export function useMe() {
  useSyncExternalStore(onMe, () => block()?.textContent ?? "", () => "");
  return me();
}

function put(who: Me) {
  const element = block()!;
  const before = me()!;
  const text = JSON.stringify({ ...who, view: before.view, needs: before.needs, home: before.home, rules: before.rules }).replaceAll("<", "\\u003c");
  if (element.textContent === text) return;
  element.textContent = text;
  dispatchEvent(new Event(CHANGED));
}

/** Signed out in the middle of work: the account menu's script says so
 * (access/bars.ts), which the server adds only where somebody is signed in. */
const signedOut = () => (window as { icebrewerSignedOut?: () => void }).icebrewerSignedOut?.();

/** The fetch from before the refusals were heeded, which all copies of this
 * module on a page share. */
const page = () => window as unknown as { icebrewerPlain?: typeof fetch };

let asking = false;
/** Asks who one is now: after a refusal, and when the window is looked at again. */
export async function askMe() {
  if (asking || !me()) return;
  asking = true;
  try {
    const answer = await (page().icebrewerPlain ?? fetch)("/me", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (answer.status === 401) signedOut();
    else if (answer.ok) {
      document.getElementById("signedOut")?.remove();
      put((await answer.json()) as Me);
    }
  } catch {
    // A silent server says so where the person asked for something.
  } finally {
    asking = false;
  }
}

if (typeof window !== "undefined" && me() && !page().icebrewerPlain) {
  const plain = (page().icebrewerPlain = window.fetch.bind(window));
  window.fetch = async (input, options) => {
    const answer = await plain(input, options);
    // The sign-in page is where a refused password is answered.
    if (!me()!.view) {
      if (answer.status === 401) signedOut();
      else if (answer.status === 403) void askMe();
    }
    return answer;
  };
  addEventListener("focus", () => void askMe());
}
