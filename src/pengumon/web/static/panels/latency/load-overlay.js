// The WAN download behind the latency chart, from the router's stored polls (/api/devices/{id}/history): what to ask,
// and which reading each point of the chart shows. No page here (tests/ui/logic/load-overlay.test.mjs).

import { has } from '../../js/values.js';

const RAW_MAX_SECONDS = 48 * 3600; // the longest range the server answers poll by poll: a longer one is cut to its newest part
const MAX_POINTS = 1000;           // the server's most: without it an answer has at most 400 buckets, too few for the chart
const NEAREST_SECONDS = 30;        // how far a poll may be from the point it is drawn at (longer for wider buckets)

// The query. `bucket`: the chart's seconds per point (a stored range): the router's figures then come averaged over buckets
// of the same width. Without it (live, an incident's window) every poll comes, unless the window is too long for that.
export function loadQuery(start, end, bucket) {
  const range = `start_time=${start}&end_time=${end}`;
  const width = bucket || (end - start > RAW_MAX_SECONDS ? 60 : 0);
  return width ? `${range}&bucket_seconds=${width}&max_points=${MAX_POINTS}` : range;
}

// The download rate in Mbps (one decimal) for each of the chart's `times`, null where no reading is near enough. `answer` is
// either form of the route: a list of polls, or {bucket_seconds, fields, rows}, a row per bucket, of which the average rate is
// read (a bucket as wide as the router's polls holds one, so a short range shows the polls themselves).
export function loadValues(answer, times, bucket = 0) {
  let readings;
  let width = 0;
  if (Array.isArray(answer)) {
    readings = answer.map((r) => [r.timestamp, r.wan_rx_rate_mbps]);
  } else {
    width = answer.bucket_seconds;
    const at = answer.fields.indexOf('ts');
    const rate = answer.fields.indexOf('rx_avg');
    // a bucket and a chart point are both named by their start: compare their middles
    readings = answer.rows.map((row) => [row[at] + (width - (bucket || 0)) / 2, row[rate]]);
  }
  readings = readings.filter(([, mbps]) => has(mbps));
  const tolerance = Math.max(NEAREST_SECONDS, 1.5 * Math.max(width, bucket || 0));
  let j = 0;
  return times.map((t) => {
    if (!readings.length) return null;
    while (j + 1 < readings.length && Math.abs(readings[j + 1][0] - t) <= Math.abs(readings[j][0] - t)) j++;
    return Math.abs(readings[j][0] - t) <= tolerance ? Math.round(readings[j][1] * 10) / 10 : null;
  });
}
