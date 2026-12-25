import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { useStrings } from "./i18n.ts";
import { nameSilentServer } from "./page.ts";
import { request, silent } from "./server.ts";

const en = JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8"));
useStrings({ ...en.raised, ...en });

/** A fetch whose answers the test gives, in any order. */
function held() {
  const calls: { answer: () => void; lose: () => void }[] = [];
  const fetch = () => new Promise<Response>((resolve, reject) => {
    calls.push({ answer: () => resolve(new Response("{}")), lose: () => reject(new TypeError("Failed to fetch")) });
  });
  return { calls, fetch: fetch as typeof globalThis.fetch };
}

/** An older request answers after a later one was lost, then a newer one answers. */
async function lostBetween(send: () => Promise<unknown>, calls: ReturnType<typeof held>["calls"], cleared: string[]) {
  const older = send(), lost = send();
  calls[1]!.lose();
  await assert.rejects(lost, TypeError);
  calls[0]!.answer();
  await older;
  assert.deepEqual(cleared, []);
  const newer = send();
  calls[2]!.answer();
  await newer;
  assert.deepEqual(cleared, [en.serverDown]);
}

test("only a request sent after the lost one takes the sentence of a silent server away", async () => {
  const real = globalThis.fetch, { calls, fetch } = held(), cleared: string[] = [];
  globalThis.fetch = fetch;
  silent.clear = (sentence) => void cleared.push(sentence);
  try {
    await lostBetween(() => request("revision", {}), calls, cleared);
  } finally {
    globalThis.fetch = real;
  }
});

test("the same on the pages which name the silent server around fetch", async () => {
  const { calls, fetch } = held(), cleared: string[] = [];
  const window = { fetch };
  Object.assign(globalThis, { window });
  try {
    nameSilentServer({ clear: (sentence) => void cleared.push(sentence) });
    await lostBetween(() => window.fetch("/list"), calls, cleared);
  } finally {
    delete (globalThis as { window?: unknown }).window;
  }
});

/** Sends one request as the editor would, and loses or answers it. */
async function orders() {
  const real = globalThis.fetch, { calls, fetch } = held();
  let shown = "";
  const is = { asked: false, waited: false, presses: 0 };
  globalThis.fetch = fetch;
  Object.assign(silent, {
    show: (s: string) => void (shown = s), clear: (s: string) => { if (shown === s) shown = ""; },
    shows: (s: string) => shown === s, asked: () => is.asked, waited: () => is.waited, presses: () => is.presses,
  });
  const go = async (answer: boolean, how: "check" | "action" | "button" | "press" = "check", route = "revision") => {
    if (how !== "check") is.presses++;
    is.asked = how === "action";
    is.waited = how === "button";
    const sent = request(route, {});
    is.asked = is.waited = false;
    const call = calls.at(-1)!;
    if (answer) { call.answer(); await sent; } else { call.lose(); await assert.rejects(sent, TypeError); }
    return shown !== "";
  };
  // Whatever an earlier case left.
  await go(true, "action");
  return { go, done: () => void (globalThis.fetch = real) };
}

test("the sentence of a silent server stands as long as what was asked last is lost", async () => {
  const { go, done } = await orders();
  try {
    // A check of its own goes with the next answer.
    await go(false);
    assert.equal(await go(true), false);
    // A button which lost its read: a check leaves it, the next press takes it.
    await go(false);
    await go(false, "button");
    assert.equal(await go(true), true);
    assert.equal(await go(true, "press"), false);
    // Also where another check was lost in between, before or after a press.
    await go(false, "button");
    await go(false);
    assert.equal(await go(true), true);
    await go(false, "press");
    assert.equal(await go(true), false);
    // A Save or Run which was lost stays, through checks, presses and lost checks.
    await go(false, "action");
    assert.equal(await go(true), true);
    assert.equal(await go(true, "press"), true);
    await go(false, "press");
    await go(false, "button");
    assert.equal(await go(true, "press"), true);
    // Until another one gets through.
    assert.equal(await go(true, "action"), false);
    // A poll during a run is a check.
    await go(false, "action", "progress");
    assert.equal(await go(true, "action", "progress"), false);
  } finally {
    done();
  }
});
