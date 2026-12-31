import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { beforeEach } from "node:test";
import { arrange, codeName, inputsOf, newStep, placesFor, unwired } from "./graph.ts";
import { useStrings } from "./i18n.ts";
import { addAfter, choosePlace, placesOf } from "./places.ts";
import { link, remove, resetHistory, selectLine, serialize, state, undoEdit } from "./store.ts";
import type { Edge, Kind, Step } from "./types.ts";

const words = JSON.parse(readFileSync(new URL("../../../icebrewer/en.json", import.meta.url), "utf8"));
useStrings({ ...words, ...words.raised });

const steps: Record<string, Kind> = {
  orders: "file", users: "file", items: "file", paid: "filt", joined: "join", all: "union", check: "chk", a: "load", b: "load",
};
function graph(...lines: string[]) {
  state.E = lines.map((line) => line.split(" ") as Edge);
  const keys = new Set(state.E.flat());
  state.N = Object.create(null);
  for (const k of Object.keys(steps)) if (keys.has(k)) state.N[k] = {
    t: steps[k], n: k, x: 0, y: 18, rules: [], s: "",
    c: { join: [["", "left"], ["", ""]], load: [["", "s." + k], ["", "overwrite"], ["", ""], ["", ""]], file: [["", k + ".csv"], ["", ""], ["", ""], ["", ""], ["", ""]] }[steps[k] as string]
      ?? [["", "x"], ["", ""]],
  } as unknown as Step;
  state.sel = state.es = null;
  state.alert = "";
  resetHistory();
}
const lines = () => state.E.map((e) => e.join(" "));
const cut = (line: string) => {
  selectLine(lines().indexOf(line));
  remove();
};
beforeEach(() => void (state.busy = false));

test("a join line which comes back takes the side it had", () => {
  graph("orders joined", "users joined", "joined a");
  cut("orders joined");
  link("orders", "joined");
  assert.deepEqual(inputsOf(state.E, "joined"), ["orders", "users"]);
  // Another step takes the empty side too.
  cut("orders joined");
  assert.deepEqual(serialize(true).joined.vacant, ["orders", null]);
  assert.equal(serialize().joined.vacant, undefined);
  state.N.items = { ...state.N.users, n: "items" };
  link("items", "joined");
  assert.deepEqual(inputsOf(state.E, "joined"), ["items", "users"]);
  assert.equal(state.N.joined.vacant, undefined);
});

test("both lines of a join come back in any order, also after undo", () => {
  graph("orders joined", "users joined", "joined a");
  cut("orders joined");
  cut("users joined");
  undoEdit();
  assert.deepEqual(state.N.joined.vacant, ["orders", null]);
  cut("users joined");
  link("users", "joined");
  link("orders", "joined");
  assert.deepEqual(inputsOf(state.E, "joined"), ["orders", "users"]);
});

test("a step which is taken away leaves its side of a join empty", () => {
  graph("orders joined", "users joined", "joined a", "items b");
  state.sel = "orders";
  remove();
  link("items", "joined");
  assert.deepEqual(inputsOf(state.E, "joined"), ["items", "users"]);
});

test("lines which cannot be say why, and the next choice takes the words away", () => {
  graph("orders joined", "users joined", "joined check", "check a", "items b", "orders all", "items all");
  const refused = (a: string, b: string) => {
    const before = lines();
    state.alert = "";
    link(a, b);
    assert.deepEqual(lines(), before);
    return state.alert;
  };
  for (const [a, b] of [["items", "joined"], ["orders", "all"], ["check", "b"], ["items", "b"], ["items", "orders"], ["joined", "joined"], ["check", "all"]])
    assert.notEqual(refused(a, b), "", `${a} ${b}`);
  selectLine(null);
  assert.equal(state.alert, "");
});

test("a line to a guarded table goes to its check, and one input replaces another", () => {
  graph("orders check", "check a", "items b");
  link("items", "a");
  assert.deepEqual(lines(), ["items check", "check a", "items b"]);
  link("orders", "b");
  assert.deepEqual(lines(), ["items check", "check a", "orders b"]);
});

test("taking away a step with one input joins what stood around it", () => {
  graph("orders paid", "paid joined", "users joined", "paid a", "paid all", "orders all");
  state.sel = "paid";
  remove();
  assert.deepEqual(lines(), ["orders joined", "users joined", "orders a", "orders all"]);
  undoEdit();
  assert.equal(lines()[0], "orders paid");
  // A join has two inputs: nothing says which one is meant.
  graph("orders joined", "users joined", "joined a");
  state.sel = "joined";
  remove();
  assert.deepEqual(lines(), []);
});

test("a step whose rows no table takes, and the place it was meant for", () => {
  graph("orders check", "check a", "orders paid", "users b");
  assert.deepEqual(unwired(state), ["paid"]);
  assert.deepEqual(placesFor(state, "paid"), [{ end: "paid", a: "orders", b: "check" }]);
  graph("orders paid");
  assert.deepEqual(unwired(state), []);
});

test("a new step goes between where one place is meant, and asks where several are", () => {
  graph("orders a");
  let key = addAfter("filt", 0, 0, "orders");
  assert.deepEqual(state.N[key].insert, { a: "orders", b: "a", i: 0 });
  choosePlace(key, "free");
  assert.equal(state.N[key].insert, undefined);
  assert.deepEqual(lines(), ["orders a", "orders " + key]);

  graph("orders a", "orders b");
  key = addAfter("filt", 0, 0, "orders");
  assert.equal(placesOf(key)!.value, "");
  assert.equal(placesOf(key)!.choices.length, 4);
  choosePlace(key, "all");
  assert.equal(state.N[key].insert!.all, true);

  // With no step chosen, any line of the job can be meant, and its only one is.
  graph("orders a");
  key = addAfter("filt", 0, 0);
  assert.deepEqual(state.N[key].insert, { a: "orders", b: "a", i: 0 });
  graph("orders a", "users b");
  key = addAfter("filt", 0, 0);
  assert.equal(state.N[key].insert, undefined);
  choosePlace(key, JSON.stringify(["users", "b"]));
  assert.deepEqual(lines().at(-1), "users " + key);
  choosePlace(key, JSON.stringify(["orders", "a"]));
  assert.deepEqual(lines(), ["orders a", "users b", "orders " + key]);
  choosePlace(key, "free");
  assert.deepEqual(lines(), ["orders a", "users b"]);
});

test("arranging keeps a chain in one straight row, the tables behind the last step", () => {
  graph("orders paid", "users joined", "paid joined", "joined a", "items b");
  arrange(state, 600);
  // Rows are the model's x, since the canvas shows the model turned.
  const row = (k: string) => state.N[k].x, column = (k: string) => state.N[k].y;
  assert.equal(row("paid"), row("orders"));
  assert.equal(row("a"), row("joined"));
  assert.equal(column("a"), column("b"));
  assert.ok(column("a") > column("joined") && column("joined") > column("paid"));
  assert.notEqual(row("orders"), row("users"));
});

test("a table of collected rows appends, so that a run which finds only the new ones keeps the old", () => {
  graph("orders a");
  state.N.code = { t: "collect", n: "code", x: 0, y: 18, rules: [], s: "", c: [["", "code/a.py"]] } as unknown as Step;
  const added = newStep(state, "load", 0, 0, "code", 100, 900).step;
  assert.equal(added.c[1][1], "append");
  assert.equal(newStep(state, "load", 0, 0, "orders", 100, 900).step.c[1][1], "overwrite");
  // A table which stood alone takes it when the line comes, unless it was set.
  state.N.b = added;
  added.c[1][1] = "overwrite";
  added.c[0][1] = "";
  link("code", "b");
  assert.equal(state.N.b.c[1][1], "append");
});

test("a new code step takes a file of its own, numbered when the name is taken", () => {
  assert.equal(codeName("refunds.yaml", "collect", []), "code/refunds_collect.py");
  assert.equal(codeName("daily", "python", ["code/daily_python.py", "code/Daily_Python_2.py"]), "code/daily_python_3.py");
  assert.equal(codeName("주문 현황.yaml", "collect", []), "code/주문_현황_collect.py");
  assert.equal(codeName("", "collect", ["code/collect.py"]), "code/collect_2.py");
});
