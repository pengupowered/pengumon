// The Speed card's chart data (panels/speed/result.js).
import assert from "node:assert/strict";
import { test } from "node:test";
import { dashboard } from "./page-stub.mjs";

const { chartOf } = await dashboard("panels/speed/result.js");

const now = Date.UTC(2026, 11, 19, 21) / 1000;
const daily = (n) => ({ plan: {}, tests: Array.from({ length: n }, (_, k) => ({ ts: now - 86400 * k, status: "ok", reason: null, headline_down_mbps: 900, headline_up_mbps: 40 })) });

test("All spans what is stored, so its axis names days until the tests cover months", () => {
  assert.equal(chartOf(daily(23), now, 180).days, 23);
  assert.equal(chartOf(daily(170), now, 180).days, 170);
});

test("every other range spans its own days, however few tests there are", () => {
  for (const range of [1, 7, 30, 90]) assert.equal(chartOf(daily(3), now, range).days, range);
});
