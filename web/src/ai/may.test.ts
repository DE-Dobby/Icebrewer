import assert from "node:assert/strict";
import { test } from "node:test";
import list from "../../../icebrewer/permissions.json" with { type: "json" };
import { offered, runsToo } from "./may.ts";

function as(permissions: string[] | null) {
  const block = permissions && { textContent: JSON.stringify({ permissions, admin: false, rules: list }) };
  (globalThis as { document?: unknown }).document = { getElementById: () => block };
}

const repair = { rerun: true };
const buttons = [{ kind: "again" }, { kind: "connect" }, { kind: "model" }, { kind: "add", step: "py" }, { kind: "add", step: "filt" }] as const;
const shown = () => buttons.filter((a) => offered(a)).map((a) => a.kind + ("step" in a ? " " + a.step : ""));

test("an answer offers no more than the role has", () => {
  as(["jobs.view", "jobs.edit", "ai.use", "tables.view"]);
  assert.equal(runsToo(repair), false);
  assert.deepEqual(shown(), ["again", "add filt"]);
});

test("with the ticks, and without sign-in, all of it is there", () => {
  for (const who of [[...list.roles.admin], null]) {
    as(who);
    assert.equal(runsToo(repair), true);
    assert.equal(runsToo({ rerun: false }), false);
    assert.equal(shown().length, buttons.length);
  }
});
