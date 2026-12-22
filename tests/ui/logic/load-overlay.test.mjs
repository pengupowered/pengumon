// The latency chart's WAN download (panels/latency/load-overlay.js): what it asks the router's history for, and which
// reading each point of the chart shows. A browser step (steps/latency.mjs) reads the drawn chart.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { loadQuery, loadValues } = await dashboard("panels/latency/load-overlay.js");

const DAY = 86400;
const FIELDS = ["ts", "rx_avg", "rx_max", "tx_avg", "tx_max"];
const answer = (bucket_seconds, rows, fields = FIELDS) => ({ bucket_seconds, fields, rows });

test("a stored range asks for buckets as wide as the chart's, never cut to 48 h; live and an incident window ask for every poll", () => {
  // the chart's widths (history.js bucketFor, js/ranges.js longBucket): 1 h, 24 h, 7 d, 30 d, 90 d, All (a year)
  for (const [span, width] of [[3600, 10], [DAY, 120], [7 * DAY, 900], [30 * DAY, 3600], [90 * DAY, 10800], [365 * DAY, DAY]]) {
    assert.equal(loadQuery(1000, 1000 + span, width), `start_time=1000&end_time=${1000 + span}&bucket_seconds=${width}&max_points=1000`);
    assert.ok(span / width <= 1000, `${span}: the server does not widen the buckets`);
  }
  assert.equal(loadQuery(1000, 1060), "start_time=1000&end_time=1060");
  assert.equal(loadQuery(0, 2 * DAY), `start_time=0&end_time=${2 * DAY}`);
  assert.match(loadQuery(0, 3 * DAY), /&bucket_seconds=60&max_points=1000$/); // (an incident of three days: poll by poll it would be cut)
});

test("bucketed rows are read by the names in `fields`, the average and not the peak", () => {
  const fields = ["rx_max", "tx_avg", "ts", "rx_avg"];
  assert.deepEqual(loadValues(answer(120, [[900, 5, 1200, 41.26], [901, 5, 1320, null]], fields), [1200, 1320], 120), [41.3, 41.3]);
});

test("at every width each point takes its own bucket, and a gap longer than the buckets stays empty", () => {
  for (const width of [10, 120, 900, 3600, 10800, DAY]) {
    const times = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((i) => i * width);
    const rows = [0, 1, 2, 9].map((i) => [i * width, 10 + i]);
    const got = loadValues(answer(width, rows, ["ts", "rx_avg"]), times, width);
    assert.deepEqual([got[0], got[1], got[2], got[9]], [10, 11, 12, 19], `${width} s: own bucket`);
    if (width >= 120) assert.deepEqual(got.slice(4, 8), [null, null, null, null], `${width} s: nothing made up in the gap`);
  }
});

test("buckets wider than the chart's (15 m: 2 s points, 10 s buckets) are matched by their middles", () => {
  const rows = [[0, 1], [10, 2], [20, 3]];
  assert.deepEqual(loadValues(answer(10, rows, ["ts", "rx_avg"]), [0, 8, 10, 18, 20], 2), [1, 1, 2, 2, 3]);
});

test("polls (live, an incident window): the nearest within 30 s, rounded; the feed's later points stay empty", () => {
  const polls = [{ timestamp: 100, wan_rx_rate_mbps: 12.34 }, { timestamp: 105, wan_rx_rate_mbps: null }, { timestamp: 110, wan_rx_rate_mbps: 20 }];
  assert.deepEqual(loadValues(polls, [70, 101, 109, 140, 141]), [12.3, 12.3, 20, 20, null]);
  assert.deepEqual(loadValues([], [1, 2]), [null, null]);
  assert.deepEqual(loadValues(answer(120, []), [1, 2], 120), [null, null]);
});
