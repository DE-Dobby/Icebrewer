import test from "node:test";
import assert from "node:assert/strict";
import { B1, H, W, bandY, buttonTops, canvasSize, fitBox, graphY, lineWidth, nearInput, positionRows, route, rowStretch, toolSpot, viewY, type Spot } from "./layout.ts";

const spot = (band: Spot["band"], x: number, y = 0): Spot => ({ band, x, y });

test("collect and serve rows are fixed, the serve band follows the lowest transform", () => {
  const spots = [spot("co", 0, 99), spot("tr", 0, B1 + 16), spot("tr", 0, B1 + 136), spot("sv", 0, 7)];
  const b2 = positionRows(spots);
  assert.equal(b2, B1 + 136 + H + 16);
  assert.deepEqual(spots.map((s) => s.y), [18, B1 + 16, B1 + 136, b2 + 16]);
  assert.equal(positionRows([spot("co", 0)]), B1 + 120);
});

test("row stretch keeps the first row and is undone by graphY", () => {
  assert.equal(viewY(18, 2), 18);
  assert.equal(graphY(viewY(300, 1.7), 1.7), 300);
  assert.equal(bandY(0, 2), 0);
  assert.equal(bandY(200, 1), 200);
});

test("a line to the next row is a curve, its button half way", () => {
  const a = spot("co", 0, 18), b = spot("tr", 100, 200);
  const [path, mx, my] = route(a, b, [a, b], 1, 2000);
  assert.equal(path, `M115 102C115 151 215 151 215 200`);
  assert.deepEqual([mx, my], [165, 151]);
});

test("a line over a row goes round the card in the way", () => {
  const a = spot("co", 0, 18), between = spot("tr", 0, 200), b = spot("tr", 0, 400);
  const [path, mx] = route(a, b, [a, between, b], 1, 2000);
  assert.match(path, / V/);
  assert.ok(mx <= between.x - 12 || mx >= between.x + W + 12);
});

test("a lane past the last card of a wide canvas is taken", () => {
  const a = spot("co", 3000, 18), between = spot("tr", 3000, 200), b = spot("tr", 3000, 400);
  assert.match(route(a, b, [a, between, b], 1, 3262)[0], / V/);
  assert.doesNotMatch(route(a, b, [a, between, b], 1, 2000)[0], / V/);
});

test("line width by row count", () => {
  assert.equal(lineWidth(undefined), 1.8);
  assert.equal(lineWidth("1"), 1.3);
  assert.equal(lineWidth("1,000"), 1 + 3 * 0.65);
  assert.equal(lineWidth("10,000,000"), 4);
});

test("canvas size, fit and stretch", () => {
  assert.deepEqual(canvasSize([spot("co", 3000)], 400, 1), { width: 3000 + W + 32, height: 1000 });
  assert.equal(fitBox([], 900, 500, 100), undefined);
  const box = fitBox([spot("co", 0, 18), spot("sv", 0, 402)], 900, 848, 100)!;
  assert.equal(box.scale, 800 / (402 + H - 18));
  assert.equal(rowStretch(box, 1.35), Math.min(2.6, Math.max(1, (800 / 1.35 - H) / (box.Y - box.y - H))));
  assert.equal(rowStretch(box, 1), 1);
});

test("band buttons follow the scroll and stay reachable", () => {
  assert.deepEqual(buttonTops([0, 120, 386], [50, 50, 50], 1, 0, 700), [12, 132, 398]);
  assert.deepEqual(buttonTops([0, 120, 386], [50, 50, 50], 1, 500, 700), [8, 62, 116]);
  assert.deepEqual(buttonTops([0, 120, 386], [50, 50, 50], 1, 0, 300), [12, 132, 238]);
});

test("the buttons of a line stand beside it, clear of the cards", () => {
  const a = spot("co", 0, 18), b = spot("tr", 0, B1 + 16);
  assert.deepEqual(toolSpot(route(a, b, [a, b], 1, 2000), a, b, [a, b], 1), { x: 115, y: (18 + H + B1 + 16) / 2, side: 1 });
  // The lane passes close to the card in the way: the gap over or under it has room.
  const between = spot("tr", 0, 220), last = spot("tr", 0, 420), all = [a, between, last];
  const at = toolSpot(route(a, last, all, 1, 2000), a, last, all, 1);
  assert.ok(at.side === -1 || at.x > between.x + W || at.y + 12 <= between.y || at.y - 12 >= between.y + H);
});

test("a line is let go near an input dot", () => {
  const spots = [spot("tr", 0, 200), spot("tr", 248, 200)];
  assert.equal(nearInput({ x: 115, y: 188 }, spots, 1, 16), spots[0]);
  assert.equal(nearInput({ x: 368, y: 190 }, spots, 1, 16), spots[1]);
  assert.equal(nearInput({ x: 115, y: 180 }, spots, 1, 16), undefined);
});
