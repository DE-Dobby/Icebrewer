// What the admin screens work out from what the server says. No DOM here.
import { closed } from "../core/can.ts";
import list from "../../../icebrewer/permissions.json" with { type: "json" };

export interface Role {
  id: string;
  name: string;
  builtin: boolean;
  /** A built-in role whose ticks were changed. */
  changed: boolean;
  permissions: string[];
  version: number;
  people: number;
  groups: number;
}

export interface User {
  id: number | string;
  name: string;
  account: "password" | "company" | "both";
  role: string | null;
  hand: boolean;
  group_roles: string[];
  disabled: boolean;
  emergency: boolean;
  waiting: boolean;
  link_pending: boolean;
  seen: number | string | null;
}

/** Those who wait for a role first, the disabled last; in each part whoever was
 * here latest stands first. */
export const ordered = (users: User[]) => {
  const rank = (u: User) => (u.disabled ? 2 : u.waiting ? 0 : 1);
  const seen = (u: User) => (u.seen ? when(u.seen).getTime() : 0);
  return [...users].sort((a, b) => rank(a) - rank(b) || seen(b) - seen(a));
};

/** The group's role where the one given by hand says something else. */
export const overruled = (user: User) =>
  user.hand && user.group_roles.length && !(user.group_roles.length === 1 && user.group_roles[0] === user.role)
    ? user.group_roles
    : null;

/** A tick brings what it needs; taking one away takes what needs it. */
export function toggled(ticks: string[], name: string, on: boolean) {
  const needs = list.needs as Record<string, string[]>;
  const found = new Set(on ? closed([...ticks, name], needs) : ticks.filter((t) => t !== name));
  for (let again = !on; again; ) {
    again = false;
    for (const tick of found)
      if (needs[tick]?.some((needed) => !found.has(needed))) {
        found.delete(tick);
        again = true;
      }
  }
  return list.permissions.map((p) => p.name).filter((p) => found.has(p));
}

export interface Entry {
  id?: number;
  time: number | string;
  person?: string;
  name?: string;
  action: string;
  kind: string;
  job: string | null;
  table: string | null;
  detail: string | null;
  outcome: string;
  count: number;
  /** What the run of this entry wrote, or why it failed. */
  ran?: { rows?: number; error?: string };
  /** The record of the change history which this save made. */
  change?: { record: string };
}

/** The jobs which entries speak of and which are still there. */
export type Jobs = Record<string, { name: string; file: string }>;

export const when = (time: number | string) => new Date(typeof time === "number" ? time * 1000 : time);
export const dayOf = (date: Date) => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;

/** Like entries in a row become one line: the same person did the same to the
 * same thing on the same day, with the same end. */
export function joined(rows: Entry[]) {
  const key = (e: Entry) => [e.person, e.action, e.job, e.table, e.outcome, dayOf(when(e.time))].join("\0");
  const groups: Entry[][] = [];
  for (const row of rows) {
    const last = groups.at(-1);
    if (last && key(last[0]!) === key(row)) last.push(row);
    else groups.push([row]);
  }
  return groups;
}

/** The version a job had first and last, of saves joined into one line; else
 * the detail which all of them share. */
export function joinedDetail(group: Entry[]) {
  const first = group.at(-1)!.detail, last = group[0]!.detail;
  if (first === last) return first;
  // Of a setting of the server the value which holds now.
  if (["memory", "parallel", "budget"].includes(group[0]!.action)) return last;
  return group[0]!.action === "save" && first && last ? `${first} → ${last}` : null;
}

export const times = (group: Entry[]) => group.reduce((sum, e) => sum + (e.count || 1), 0);
