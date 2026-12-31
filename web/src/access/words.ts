// The words for what the server names: roles, actions of the record, times.
import { permissionName } from "../core/can.ts";
import { fill, lang, t } from "../core/i18n.ts";
import type { Key } from "../core/i18n.ts";
import { dayOf, when } from "./model.ts";
import type { Role } from "./model.ts";

const builtin: Record<string, Key> = { viewer: "roleViewer", editor: "roleEditor", admin: "roleAdmin" };

export function roleName(id: string | null, roles: Role[] = [], own?: string | null) {
  if (!id) return t("acNoRole");
  const key = builtin[id];
  return key ? t(key) : (own ?? roles.find((r) => r.id === id)?.name ?? t("acNoRole"));
}

const actions: Record<string, Key> = {
  save: "acDidSave", register: "acDidRegister", delete: "acDidDelete", run: "acDidRun", start: "acDidRun",
  run_all: "acDidRunAll", resume_all: "acDidResume", resume_run: "acDidResume", accept_run: "acDidAccept", hold_setting: "acDidHoldSetting", range_start: "acDidRange",
  retry_now: "acDidRetry", export: "acDidExport", rollback: "acDidRollback", table_rollback: "acDidRollback",
  care_start: "acDidCare", care_stop: "acDidCareStop", range_stop: "acDidStop", retry_stop: "acDidStop",
  changes_restore: "acDidRestoreChange", changes_record: "acDidRecordChange", keep: "acDidKeep", keep_undo: "acDidKeep",
  schedule_save: "acDidSchedule", schedule_pause: "acDidPause", schedule_resume: "acDidScheduleResume",
  schedule_on: "acDidScheduleOn", schedule_off: "acDidScheduleOff",
  schedule_place: "acDidSchedulePlace", schedule_airflow_taken: "acDidAirflowTaken", notify_set: "acDidNotifySet", notify_remove: "acDidNotifyOff", notify_test: "acDidNotifyTest", ai_job_apply: "acDidAiApply", ai_job_start: "acDidAiAsk", ai_job_history: "acDidAiPastClear", answer: "acDidAiAnswer",
  changes_settings: "acDidGit", changes_remote: "acDidGit", changes_send: "acDidGitSend",
  changes_receive: "acDidGitReceive", line: "acDidStop", memory: "acDidServer", parallel: "acDidServer",
  budget: "acDidServer", "connections:add": "acDidConnAdd", "connections:edit": "acDidConnEdit",
  "connections:remove": "acDidConnRemove", "connections:use": "acDidConnUse", "connections:noai": "acDidConnEdit",
  "python:save": "acDidPython", "python:enable": "acDidPythonAllow", "python:disable": "acDidPythonRevoke",
  "python:interpreter": "acDidServer", users_add: "acDidUserAdd", users_role: "acDidUserRole",
  users_link: "acDidPasswordLink", users_signout: "acDidUserSignout", users_disable: "acDidUserDisable",
  users_merge: "acDidUserMerge", roles_save: "acDidRoleSave", roles_delete: "acDidRoleDelete",
  roles_reset: "acDidRoleReset",
  signin_save: "acDidSigninSave", signin_enable: "acDidSigninOn", signin_off: "acDidSigninOff",
  signin_rules: "acDidRules", signin_passwords: "acDidPasswords", sign_in: "acDidSignIn",
  first_sign_in: "acDidFirstSignIn", sign_in_failed: "acDidSignInFailed", sign_out: "acDidSignOut",
  password_changed: "acDidPasswordChange", password_link: "acDidPasswordLink", joined: "acDidJoined",
  refused: "acDidRefused", run_failed: "acDidRunFailed", password_reset: "acDidPasswordReset",
};

/** ``kind``: what did not reach the AI is not said to have sent data. */
export function actionName(action: string, kind?: string) {
  const unsent = kind === "fail" && (action === "ai_job_start" || action === "answer");
  const key = unsent ? "acDidAiFailed" : actions[action];
  return key ? t(key) : action;
}

// A built-in role is kept as its id, one which somebody made as its name.
const roleSaid = (id: string) => (id === "None" || !id ? t("acNoRole") : builtin[id] ? t(builtin[id]!) : id);

/** "['jobs.view'] → []" as what was switched on and off. */
function ticksSaid(was: string, now: string) {
  const list = (text: string) => [...text.matchAll(/'([a-z_.]+)'/g)].map((m) => m[1]!);
  const before = list(was), after = list(now);
  const said = (names: string[]) => names.map(permissionName).join(", ");
  const on = after.filter((n) => !before.includes(n)), off = before.filter((n) => !after.includes(n));
  return (
    [on.length ? fill(t("acTurnedOn"), { list: said(on) }) : "", off.length ? fill(t("acTurnedOff"), { list: said(off) }) : ""]
      .filter(Boolean)
      .join(" · ") || t("acSameTicks")
  );
}

const settings: Record<string, Key> = { memory: "memoryPanel", parallel: "parallelLimit", budget: "memoryPanel" };
const budgets: Record<string, Key> = { light: "memLight", normal: "memNormal", much: "memMuch", custom: "memCustom" };

/** "parallel=auto" as the setting and its new value in words. */
function settingSaid(detail: string) {
  const found = /^(memory|parallel|budget)=(\S+)(?: (\S+) (\d+))?$/.exec(detail);
  if (!found) return detail;
  const [, name, value, size, jobs] = found;
  const shown =
    name === "budget" && budgets[value!]
      ? t(budgets[value!]!) + (size ? ` (${fill(t("memEach"), { memory: size, jobs: jobs! })})` : "")
      : value === "auto" ? t("parallelDefault") : value;
  return `${t(settings[name!]!)}: ${shown}`;
}

const signinNames: Record<string, Key> = {
  provider: "acProvider", client_id: "acClientId", issuer: "acIssuer", groups_claim: "acGroupsClaim",
  scopes: "acScopes", hosted_domain: "acDomain", ca_file: "acCaFile", session_hours: "acSessionHours",
  sign_out_at_provider: "acProviderSignOut",
};

/** "client_id=abc · client_secret": the settings which changed; the secret has no value. */
function signinSaid(detail: string) {
  return detail
    .split(" · ")
    .map((part) => {
      if (part === "client_secret") return fill(t("acSecretChanged"), { name: t("acSecret") });
      const at = part.indexOf("=");
      const key = signinNames[part.slice(0, at)];
      if (at < 0 || !key) return part;
      const value = part.slice(at + 1);
      return `${t(key)}: ${value === "True" ? t("acTicked") : value === "False" ? t("acNotTicked") : value || t("acNone")}`;
    })
    .join(" · ");
}

/** A change of roles as one reads it. */
function roleDetail(action: string, detail: string) {
  if (action === "users_add" || action === "users_role") {
    const at = detail.lastIndexOf(": ");
    if (at < 0) return detail;
    return detail.slice(0, at + 2) + detail.slice(at + 2).split(" → ").map(roleSaid).join(" → ");
  }
  if (action === "roles_delete") return detail.split(" → ").map(roleSaid).join(" → ");
  if (action === "roles_save" || action === "roles_reset") {
    const found = /^(.*): (\[[^\]]*\]) → (\[[^\]]*\])$/s.exec(detail);
    return found ? `${roleSaid(found[1]!)}: ${ticksSaid(found[2]!, found[3]!)}` : detail;
  }
  return detail
    .split(", ")
    .map((rule) => {
      const at = rule.lastIndexOf(": ");
      return at < 0 ? rule : `${rule.slice(0, at)} → ${roleSaid(rule.slice(at + 2))}`;
    })
    .join(", ");
}

/** What was refused is named by the operation it asked for. */
export function detailOf(action: string, detail: string | null) {
  if (!detail) return "";
  if (action === "memory" || action === "parallel" || action === "budget") return settingSaid(detail);
  if (action === "signin_save") return signinSaid(detail);
  if (action === "signin_passwords") return t(detail === "emergency" ? "acOnlyEmergency" : "acEveryone");
  if (/^(users_(add|role)|roles_(save|reset|delete)|signin_rules)$/.test(action)) return roleDetail(action, detail);
  if (action === "users_disable") return detail.replace(/: True$/, `: ${t("acDisabled")}`).replace(/: False$/, `: ${t("acEnable")}`);
  if (action === "ai_job_start" || action === "answer")
    return detail === "$ICEBREWER_AI_URL" ? t("acSentSettings") : t("acSentTo", { name: detail });
  return action === "refused" ? actionName(detail) : detail;
}

const SHORT: [Key, [string, Key][]][] = [
  ["acGroupJobs", [["jobs.view", "acDoView"], ["jobs.run", "acDoRun"], ["jobs.edit", "acDoEdit"], ["python.write", "acDoPython"], ["ai.use", "acDoAi"]]],
  ["acGroupTables", [["tables.view", "acDoView"], ["tables.download", "acDoDownload"], ["tables.maintain", "acDoMaintain"]]],
];

/** One line of what a role may do, for whoever gives it to somebody. */
export function mayDo(role: Role | undefined) {
  if (!role) return "";
  if (role.id === "admin") return t("acMayAll");
  const has = new Set(role.permissions);
  const parts = SHORT.map(([group, ticks]) => {
    const found = ticks.filter(([name]) => has.has(name)).map(([, word]) => t(word));
    return found.length ? `${t(group)}: ${found.join(", ")}` : "";
  });
  for (const name of ["connections.manage", "audit.view"]) if (has.has(name)) parts.push(permissionName(name));
  const said = parts.filter(Boolean).join(" · ");
  return said ? t("acMay", { what: said }) : t("acMayNothing");
}

const clock = (date: Date) => date.toLocaleTimeString(lang(), { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

export function dayName(date: Date, now = new Date()) {
  if (dayOf(date) === dayOf(now)) return t("acToday");
  const before = new Date(now);
  before.setDate(now.getDate() - 1);
  if (dayOf(date) === dayOf(before)) return t("acYesterday");
  return date.toLocaleDateString(lang(), {
    month: "short", day: "numeric", ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

export const timeOnly = (time: number | string) => clock(when(time));
export const dayTime = (time: number | string) => `${dayName(when(time))} ${clock(when(time))}`;
/** For the list of people: the time today, else the day. */
export const lastSeen = (time: number | string | null) => {
  if (!time) return t("acNever");
  const date = when(time);
  if (Date.now() - date.getTime() < 120_000) return t("acNow");
  return dayOf(date) === dayOf(new Date()) ? clock(date) : dayName(date);
};

export { fill };
