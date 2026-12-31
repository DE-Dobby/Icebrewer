import assert from "node:assert/strict";
import { test } from "node:test";
import { joined, joinedDetail, ordered, overruled, times, toggled } from "./model.ts";
import type { Entry, User } from "./model.ts";

const user = (name: string, more: Partial<User> = {}): User => ({
  id: name, name, account: "password", role: "viewer", hand: true, group_roles: [],
  disabled: false, emergency: false, waiting: false, link_pending: false, seen: null, ...more,
});

test("who waits comes first and who is disabled last", () => {
  const found = ordered([user("a", { disabled: true }), user("b"), user("c", { waiting: true }), user("d")]);
  assert.deepEqual(found.map((u) => u.name), ["c", "b", "d", "a"]);
});

test("who was here latest comes first, and who never was comes last", () => {
  const found = ordered([user("never"), user("old", { seen: 100 }), user("new", { seen: 200 })]);
  assert.deepEqual(found.map((u) => u.name), ["new", "old", "never"]);
});

test("a role by hand is told apart from the group's only where they differ", () => {
  assert.equal(overruled(user("a")), null);
  assert.equal(overruled(user("a", { group_roles: ["viewer"] })), null);
  assert.deepEqual(overruled(user("a", { group_roles: ["editor"] })), ["editor"]);
  assert.equal(overruled(user("a", { hand: false, group_roles: ["editor"] })), null);
});

test("a tick brings what it needs and takes what needs it", () => {
  assert.deepEqual(toggled([], "ai.use", true), ["jobs.view", "jobs.edit", "ai.use", "tables.view"]);
  assert.deepEqual(toggled(["jobs.view", "jobs.edit", "ai.use", "tables.view"], "tables.view", false), ["jobs.view"]);
  assert.deepEqual(toggled(["jobs.view", "jobs.run"], "jobs.view", false), []);
});

const entry = (time: string, more: Partial<Entry> = {}): Entry => ({
  time, person: "1", action: "save", kind: "change", job: "orders", table: null, detail: null, outcome: "ok", count: 1, ...more,
});

test("like entries in a row become one line", () => {
  const rows = [
    entry("2026-12-30T19:02:00"),
    entry("2026-12-30T18:58:00"),
    entry("2026-12-30T18:22:00", { action: "run" }),
    entry("2026-12-30T18:00:00"),
    entry("2026-12-29T18:00:00"),
    entry("2026-12-29T17:00:00", { person: "2" }),
    entry("2026-12-29T16:00:00", { person: "2", count: 3 }),
    entry("2026-12-29T15:00:00", { person: "2", outcome: "failed" }),
  ];
  const groups = joined(rows);
  assert.deepEqual(groups.map((g) => g.length), [2, 1, 1, 1, 2, 1]);
  assert.equal(times(groups[4]!), 4);
});

test("joined saves say from which version to which", () => {
  assert.equal(joinedDetail([entry("", { detail: "v6" }), entry("", { detail: "v3" })]), "v3 → v6");
  assert.equal(joinedDetail([entry("", { action: "run", detail: "1 row" }), entry("", { action: "run", detail: "2 rows" })]), null);
  assert.equal(joinedDetail([entry("", { detail: "v6" }), entry("", { detail: "v6" })]), "v6");
});
