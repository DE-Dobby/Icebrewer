import { test } from "node:test";
import assert from "node:assert/strict";
import { applied, edited, filed, isIn, nextSeq, redone, reread, start, undone, type Place, type Step } from "./place.ts";

/* The editor as it undoes: each job it holds knows which drafts are truly in it. */
interface Job { job: string; has: number[] }
interface World {
  now: Job; previous: Job[]; future: Job[]; file: Job; hands: number;
  steps: (Step & { id: number })[]; place: Place; made: number; said: string;
}
const first = (): World => {
  const now = { job: "A", has: [] };
  return { now, previous: [], future: [], file: now, hands: 0, steps: [], place: start(), made: 0, said: "" };
};

/** The job a draft leads to: any of these, so that one draft takes another back. */
const JOBS = ["A", "B", "C"];
type Move = "apply:A" | "apply:B" | "apply:C" | "undo" | "redo" | "reload" | "hand" | "save";

function step(w: World, move: Move): World | null {
  const next = { ...w, said: w.said + " " + move };
  if (move.startsWith("apply:")) {
    const job = move.slice(6), seq = nextSeq(w.place);
    if (job === w.now.job || seq >= 3) return null;
    const id = (next.made = w.made + 1);
    next.now = { job, has: [...w.now.has, id] };
    next.steps = [...w.steps.filter((x) => x.seq < seq), { seq, id, before: w.now.job, after: job }];
    next.previous = [...w.previous, w.now];
    next.future = [];
    next.place = applied(w.place);
  } else if (move === "hand") {
    if (w.hands) return null;
    next.hands = 1;
    next.now = { job: "h", has: w.now.has };
    next.previous = [...w.previous, w.now];
    next.future = [];
    next.place = edited(w.place);
  } else if (move === "undo") {
    if (!w.previous.length) return null;
    next.now = w.previous[w.previous.length - 1]!;
    next.previous = w.previous.slice(0, -1);
    next.future = [...w.future, w.now];
    next.place = undone(w.steps, w.place, w.now.job, next.now.job, !next.previous.length);
  } else if (move === "redo") {
    if (!w.future.length) return null;
    next.now = w.future[w.future.length - 1]!;
    next.future = w.future.slice(0, -1);
    next.previous = [...w.previous, w.now];
    next.place = redone(w.steps, w.place, next.now.job);
  } else if (move === "save") {
    // Nothing to save where the job is the file's.
    if (w.file.job === w.now.job) return null;
    next.file = w.now;
    next.place = filed(w.place);
  } else {
    const disk = w.now.job !== w.file.job;
    next.previous = disk ? [w.file] : [];
    next.future = [];
    next.place = reread(w.steps, start(w.place.at, w.place.file), w.now.job, disk);
  }
  return next;
}

const said = (w: World) => w.steps.filter((x) => isIn(w.place, x.seq)).map((x) => x.seq);
const truth = (w: World) => w.steps.filter((x) => w.now.has.includes(x.id)).map((x) => x.seq);

function every(moves: Move[], depth: number, check: (w: World) => void) {
  const go = (w: World, left: number) => {
    check(w);
    if (!left) return;
    for (const move of moves) {
      const next = step(w, move);
      if (next) go(next, left - 1);
    }
  };
  go(first(), depth);
}

const EDITS: Move[] = ["apply:A", "apply:B", "apply:C", "undo", "redo", "reload"];

test("every order of apply, undo, redo and reload says what is in the job", () => {
  every(EDITS, 8, (w) => assert.deepEqual(said(w), truth(w), w.said));
});

test("the same with an edit by hand between", () => {
  every([...EDITS, "hand"], 7, (w) => assert.deepEqual(said(w), truth(w), w.said));
});

test("the same with a save between", () => {
  every([...EDITS, "save"], 7, (w) => assert.deepEqual(said(w), truth(w), w.said));
});

test("the same with a save and an edit by hand", () => {
  every([...EDITS, "save", "hand"], 6, (w) => assert.deepEqual(said(w), truth(w), w.said));
});

test("a draft which takes the first back, then two undos: neither is in, none again", () => {
  let w = first();
  for (const move of ["apply:B", "apply:A", "undo"] as Move[]) w = step(w, move)!;
  assert.deepEqual(said(w), [0]);
  w = step(w, "undo")!;
  assert.deepEqual(said(w), []);
  w = step(w, "redo")!;
  assert.deepEqual(said(w), [0]);
  w = step(w, "redo")!;
  assert.deepEqual(said(w), [0, 1]);
});
