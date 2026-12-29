import test from "node:test";
import assert from "node:assert/strict";
import { B1, CY, EDGE, H, NH, NW, canvasSize, dragSpot, fitBox, fromView, lineWidth, nearInput, positionRows, route, toView, toolSpot, type Spot } from "./layout.ts";

const spot = (band: Spot["band"], x: number, y = 0): Spot => ({ band, x, y });

test("collect and serve rows are fixed, the serve band follows the lowest transform", () => {
  const spots = [spot("co", 0, 99), spot("tr", 0, B1 + 16), spot("tr", 0, B1 + 136), spot("sv", 0, 7)];
  const b2 = positionRows(spots);
  assert.equal(b2, B1 + 136 + H + 16);
  assert.deepEqual(spots.map((s) => s.y), [18, B1 + 16, B1 + 136, b2 + 16]);
  assert.equal(positionRows([spot("co", 0)]), B1 + 120);
});

test("the job's rows are columns from left to right, and back", () => {
  const source = toView({ x: 100, y: 18 }), next = toView({ x: 348, y: B1 + 16 });
  assert.ok(next.x > source.x + NW && next.y > source.y + NH);
  assert.deepEqual(fromView(toView({ x: 500, y: 256 })), { x: 500, y: 256 });
});

test("a line runs from the right of a step to the left of the next, its button on it", () => {
  const a = { x: 0, y: 100 }, b = { x: 300, y: 200 };
  const found = route(a, b, [a, b]);
  const x = NW / 2 + EDGE, X = 300 + NW / 2 - EDGE, m = (X - x) / 2;
  assert.equal(found[0], `M${x} ${100 + CY}C${x + m} ${100 + CY} ${X - m} ${200 + CY} ${X} ${200 + CY}`);
  assert.deepEqual(toolSpot(found, [a, b]), { x: (x + X) / 2, y: 150 + CY });
});

test("a line past a step goes round it", () => {
  const a = { x: 0, y: 200 }, between = { x: 300, y: 200 }, b = { x: 600, y: 200 };
  const found = route(a, b, [a, between, b]);
  assert.match(found[0], /H/);
  const at = toolSpot(found, [a, between, b]);
  assert.ok(at.y < between.y || at.y > between.y + NH);
  assert.doesNotMatch(route(a, b, [a, b])[0], /H/);
});

test("line width by row count", () => {
  assert.equal(lineWidth(undefined), 1.8);
  assert.equal(lineWidth("1"), 1.3);
  assert.equal(lineWidth("1,000"), 1 + 3 * 0.35);
  assert.equal(lineWidth("10,000,000,000"), 3);
});

test("canvas size and fit", () => {
  assert.deepEqual(canvasSize([{ x: 3000, y: 100 }]), { width: 3000 + NW + 200, height: 700 });
  assert.equal(fitBox([], 900, 500), undefined);
  const box = fitBox([{ x: 0, y: 0 }, { x: 1000, y: 0 }], 900, 848)!;
  assert.equal(box.scale, (900 - 64) / (1000 + NW));
});

test("a dragged source keeps its column, a transform goes where it is put", () => {
  const size = { width: 2000, height: 1000 }, at = toView({ x: 500, y: 256 });
  assert.deepEqual(dragSpot("co", at, { x: 0, y: 0 }, size), { x: 500 });
  assert.deepEqual(dragSpot("tr", at, { x: 0, y: 0 }, size), { x: 500, y: 256 });
  assert.equal(dragSpot("tr", { x: 0, y: 0 }, { x: 0, y: 0 }, size).y, B1 + 16);
});

test("a line is let go near an input dot", () => {
  const spots = [{ x: 200, y: 0 }, { x: 200, y: 200 }];
  const dot = 200 + NW / 2 - EDGE;
  assert.equal(nearInput({ x: dot, y: CY - 12 }, spots, 16), spots[0]);
  assert.equal(nearInput({ x: dot + 3, y: 200 + CY }, spots, 16), spots[1]);
  assert.equal(nearInput({ x: dot, y: CY - 20 }, spots, 16), undefined);
});
