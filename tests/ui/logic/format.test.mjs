// Numbers and lengths of time in words (js/format.js).
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { formatBytes, formatDuration, formatMs, percentText } = await dashboard("js/format.js");

// each: [what it is given, what it must say]
const table = (say, rows) => { for (const [given, want] of rows) assert.equal(say(given), want, `given ${given}`); };

test("a percentage never rounds to a clean 0 or 100", () => {
  table(percentText, [[0, "0.00%"], [0.001, "<0.01%"], [99.95, "99.95%"], [99.996, ">99.99%"], [100, "100.00%"], [null, "–"]]);
});

test("byte counts in a router's units", () => {
  table(formatBytes, [[0, "0 B"], [12_000, "12 kB"], [999_960, "1 MB"], [350e6, "350 MB"], [2.2e9, "2.2 GB"], [null, "–"], [NaN, "–"]]);
});

test("a round trip: a tenth below 100 ms, whole above, a dash for none", () => {
  table(formatMs, [[0, "0.0"], [12.34, "12.3"], [123.4, "123"], [null, "–"], [undefined, "–"]]);
  assert.equal(formatMs(12.34, { unit: true }), "12.3 ms");
});

test("a length of time, rounded once: no minute says 60 seconds and no hour 60 minutes", () => {
  const short = (...seconds) => seconds.map((s) => formatDuration(s)).join("|");
  const fine = (...seconds) => seconds.map((s) => formatDuration(s, { fine: true })).join("|");
  assert.equal(short(null, 0, 45, 59.6, 60, 119, 119.7, 3599.6, 3600, 3720, 172799, 172800, 190800), "-|0s|45s|1m|1m|1m|2m|1h 0m|1h 0m|1h 2m|47h 59m|2d 0h|2d 5h");
  assert.equal(fine(null, undefined, 0, 5, 59.4, 59.6, 60, 65, 119.7, 3599.4, 3599.6, 3629, 3650, 7199.9, 90000), "-|-|0s|5s|59s|1m 00s|1m 00s|1m 05s|2m 00s|59m 59s|1h 00m|1h 00m|1h 01m|2h 00m|25h 00m");
});
