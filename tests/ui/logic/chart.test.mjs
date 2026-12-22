// Which labels of a chart's time axis are printed (js/chart.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { dashboard } from "./page-stub.mjs";

const { roomyLabels } = await dashboard("js/chart.js");

// `n` labels of `width` px, one every `every` px
const row = (n, every, width) => Array.from({ length: n }, (_, i) => ({ at: i * every, width }));

test("labels with room between them are all printed", () => {
  assert.deepEqual(roomyLabels(row(8, 44, 36)), [0, 1, 2, 3, 4, 5, 6, 7], "8 px free");
});

test("without room for all, every second or third is printed, counted back from the newest", () => {
  assert.deepEqual(roomyLabels(row(8, 43, 36)), [1, 3, 5, 7], "7 px free");
  assert.deepEqual(roomyLabels(row(8, 20, 36)), [1, 4, 7]);
});

test("one pair too close is enough, however far apart the others are", () => {
  assert.deepEqual(roomyLabels([0, 100, 130, 230].map((at) => ({ at, width: 36 }))), [1, 3]);
});

test("the two ends are printed when nothing between them fits, and the newest alone when not even they do", () => {
  assert.deepEqual(roomyLabels(row(5, 30, 108)), [0, 4]);
  assert.deepEqual(roomyLabels(row(2, 100, 108)), [1]);
  assert.deepEqual(roomyLabels(row(1, 1, 36)), [0]);
  assert.deepEqual(roomyLabels([]), []);
});
