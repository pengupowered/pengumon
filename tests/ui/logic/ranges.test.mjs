// The ranges a chart offers and the ticks of its time axis (js/ranges.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { dashboard } from "./page-stub.mjs";

const { distinctTickIndexes, longBucket, monthLabel, monthTicks, rangeOptions } = await dashboard("js/ranges.js");

// `runs`: how many points in a row share each label
const labels = (runs) => runs.flatMap((n, i) => Array(n).fill(`label ${i}`));
const at = (runs, most) => distinctTickIndexes(labels(runs), most)?.map((t) => t.value) ?? null;

test("a tick stands at the first point of each month", () => {
  assert.deepEqual(at([31, 30, 31]), [0, 31, 61]);
});

test("a first month cut short by the window gets no label: it would be printed over the next one", () => {
  assert.deepEqual(at([9, 31, 31, 30, 31, 30, 19], 6), [9, 40, 71, 101, 132, 162]);
  assert.deepEqual(at([20, 31, 31]), [0, 20, 51], "with room for it, it keeps its label");
});

test("more labels than fit are thinned, and the last one stays", () => {
  const ticks = at(Array(30).fill(24), 5);
  assert.equal(ticks.length, 5);
  assert.equal(ticks[0], 0);
  assert.equal(ticks.at(-1), 29 * 24);
});

test("labels that never repeat keep the axis's own ticks", () => {
  assert.equal(at([1, 1, 1]), null);
});

test("the months of a long axis: every one, or every second or third when their labels need more room", () => {
  const [min, max] = [Date.UTC(2026, 5, 22), Date.UTC(2026, 11, 19)]; // June 22 to December 19
  const day = 86400000;
  const words = (apart) => monthTicks(min, max, apart).map(monthLabel).join();
  assert.equal(words(), "Jul 2026,Aug 2026,Sep 2026,Oct 2026,Nov 2026,Dec 2026");
  assert.equal(words(28 * day), words());
  assert.equal(words(35 * day), "Jul 2026,Sep 2026,Nov 2026");
  assert.equal(words(60 * day), "Jul 2026,Oct 2026");
});

test("a chart offers the ranges its data has: from its finest step to how long that kind of data is kept", () => {
  const offered = (args) => rangeOptions(args).map((o) => o.words.replace(/^Last /, "")).join(", ");
  const kept = (days) => offered({ days, min: "1h" });
  assert.equal(kept(180), "hour, 24 hours, 7 days, 30 days, 90 days, All · 180 d");
  assert.equal(kept(365), "hour, 24 hours, 7 days, 30 days, 90 days, All · 1 y");
  assert.equal(kept(90), "hour, 24 hours, 7 days, 30 days, 90 days", "All would repeat 90 d");
  assert.equal(kept(60), "hour, 24 hours, 7 days, 30 days, All · 60 d");
  assert.equal(kept(30), "hour, 24 hours, 7 days, 30 days");
  assert.equal(offered({ days: 0, min: "7d" }), "7 days, 30 days, 90 days, All", "kept forever: All has no number");
  assert.equal(offered({ days: 180, min: "24h" }), "24 hours, 7 days, 30 days, 90 days, All · 180 d");
  assert.equal(offered({ days: 180, min: "1h", live: true, quarter: true }), "Live, 15 minutes, hour, 24 hours, 7 days, 30 days, 90 days, All · 180 d");
  assert.equal(offered({ min: "1h", max: "30d", all: false }), "hour, 24 hours, 7 days, 30 days", "the AI pack");
});

test("a long range is asked for in 400 to 800 points", () => {
  assert.deepEqual([90, 180, 365].map((d) => Math.round((d * 86400) / longBucket(d * 86400))), [720, 720, 730]);
});
