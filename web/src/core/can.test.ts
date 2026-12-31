import assert from "node:assert/strict";
import { test } from "node:test";
import list from "../../../icebrewer/permissions.json" with { type: "json" };
import { can, closed, gate, has, mayOpen } from "./can.ts";
import type { Operation } from "./can.ts";
import { useStrings } from "./i18n.ts";

useStrings({ needsPermission: "needs {permission}", permJobsEdit: "Change jobs", notAllowed: "no" } as Record<string, string>);

function as(role: keyof typeof list.roles | string[] | null, admin = false) {
  const block = role && {
    textContent: JSON.stringify({ permissions: typeof role === "string" ? list.roles[role as "viewer"] : role, admin, rules: list }),
  };
  (globalThis as { document?: unknown }).document = { getElementById: () => block };
}

test("without sign-in everything is allowed", () => {
  as(null);
  for (const operation of Object.keys(list.operations)) assert.ok(can(operation as Operation), operation);
  assert.ok(has("admin") && mayOpen("/admin"));
  assert.deepEqual(gate("save"), {});
});

test("a viewer looks and downloads, and nothing else", () => {
  as("viewer");
  assert.ok(can("list") && can("export") && can("memory") && can("line") && can("me"));
  for (const operation of ["save", "start", "run", "flow", "answer", "care_start", "users_list", "audit_list"] as const)
    assert.equal(can(operation), false, operation);
  assert.equal(can("memory", { value: 1 }), false);
  assert.equal(can("line", { op: "x" }), false);
  assert.equal(can("connections"), false);
  assert.deepEqual(gate("save"), { disabled: true, title: "needs Change jobs" });
});

test("a role which runs registered jobs does not make jobs of files", () => {
  as(["jobs.view", "jobs.run"]);
  assert.ok(can("start") && can("start", { job: "a" }) && can("range_start", { job: "a" }));
  assert.equal(can("start", { filename: "a.yaml" }), false);
  assert.equal(can("range_start", { job: {} }), false);
  assert.equal(can("run"), false);
  assert.ok(can("append-risk", { registered: true }));
  assert.equal(can("append-risk", { registered: true, filename: "a.yaml" }), false);
});

test("a choice the list does not know is refused to everybody", () => {
  as("admin", true);
  assert.equal(can("python", {}), false);
  assert.equal(can("python", { op: "toString" }), false);
  assert.equal(can("connections", { action: "__proto__" }), false);
  assert.ok(can("users_list") && can("connections", { action: "add" }) && can("connections"));
});

test("admin alone does what is no tick", () => {
  as([...list.roles.admin], false);
  assert.equal(can("users_list"), false);
  assert.ok(mayOpen("/admin") && can("audit_list"));
});

test("a tick brings what it needs", () => {
  assert.deepEqual([...closed(["python.write"])].sort(), ["jobs.edit", "jobs.view", "python.write", "tables.view"]);
});

test("scheduling table care needs the right to clean up tables", () => {
  as(["jobs.view", "jobs.edit", "tables.maintain"]);
  assert.equal(can("schedule_save"), false);
  assert.equal(can("schedule_save", { changes: { daily: null } }), false);
  assert.ok(can("schedule_save", { changes: { maintain: null } }));
  as(["jobs.view", "jobs.run", "jobs.edit"]);
  assert.ok(can("schedule_save") && can("schedule_save", { changes: { daily: null } }));
  assert.equal(can("schedule_save", { changes: { maintain: null } }), false);
  as("editor");
  assert.equal(can("schedule_save", { changes: { maintain: null } }), list.roles.editor.includes("tables.maintain"));
});
