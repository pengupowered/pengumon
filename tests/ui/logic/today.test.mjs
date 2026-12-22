// "The last 24 hours" under Path health's verdict, and "Good for calls" on the Reliability card.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { presentDay, unwatched } = await dashboard("panels/diagnosis/day.js");
const { callsText } = await dashboard("panels/report/model.js");
const { localFormat } = await dashboard("js/clock.js");
const hm = (ts) => localFormat(ts * 1000, { hour: "2-digit", minute: "2-digit" }); // as the reader's locale writes it

const now = new Date(2026, 0, 15, 20, 0).getTime() / 1000;
const at = (h, m = 0) => new Date(2026, 0, 15, h, m).getTime() / 1000;
const outage = (start, minutes, extra = {}) => ({ severity: "critical", ongoing: false, places: ["line"], start_time: start, end_time: start + minutes * 60,
  duration_seconds: minutes * 60, down_seconds: minutes * 60, affected_seconds: minutes * 60, ...extra });
const open = (start) => outage(start, 0, { ongoing: true, end_time: null, down_seconds: now - start });

test("nothing happened, one outage, several, one going on", () => {
  assert.deepEqual(presentDay([], 0, now), { level: "good", text: "No outages in the last 24 hours.", link: null });
  const one = presentDay([outage(at(4, 52), 8, { places: ["line", "isp"] })], 0, now);
  assert.equal(one.text, "Last 24 h: 1 outage, 8 min, at " + hm(at(4, 52)) + ", on the line or provider.");
  assert.deepEqual([one.level, one.link.label, one.link.start, one.link.end], ["warn", "See it", at(4, 52) - 1, at(5) + 1]);
  assert.match(presentDay([outage(at(19, 0) - 86400, 1, { places: ["router"] })], 0, now).text, new RegExp(`yesterday at ${hm(at(19))}, on your home network \\(router\\)\\.$`));
  const three = presentDay([open(at(19, 54)), outage(at(9), 5), outage(at(4, 52), 6, { places: ["dns"] })], 0, now);
  assert.equal(three.text, "Last 24 h: 3 outages, 17 min, on the line or provider and DNS. One is going on now, since " + hm(at(19, 54)) + " (6 min).");
  assert.deepEqual([three.level, three.link.label, three.link.window, three.link.end], ["crit", "See them", "Last 24 hours", now]);
  assert.equal(presentDay([open(at(19, 54))], 0, now).text, "Last 24 h: 1 outage, going on since " + hm(at(19, 54)) + " (6 min), on the line or provider.");
});

test("degraded spells are not outages, and are not hidden behind 'no outages'", () => {
  const warn = outage(at(9), 12, { severity: "warning", down_seconds: 0 });
  const only = presentDay([warn], 0, now);
  assert.equal(only.text, "Last 24 h: no outages, but 1 degraded spell, 12 min, at " + hm(at(9)) + ", on the line or provider.");
  assert.deepEqual([only.level, only.link.window], ["warn", `Degraded spell at ${hm(at(9))}`]);
  assert.match(presentDay([warn, outage(at(7), 2)], 0, now).text, /^Last 24 h: 1 outage, 2 min/);
});

test("what is not known is not said", () => {
  assert.equal(presentDay(null, 0, now), null);
  assert.equal(presentDay(undefined, 0, now), null);
  assert.equal(presentDay([], null, now), null);
  assert.equal(presentDay([], 6 * 3600 + 900, now).text, "No outages in the last 24 hours. Not watched for 6 h of that time.");
});

test("the time not watched comes from the uptime blocks, the one still filling left out", () => {
  const up = (...cells) => ({ bounds: [...Array(cells[0].length + 1).keys()].map((i) => i * 900), targets: cells.map((c) => ({ cells: c })) });
  assert.equal(unwatched(up(["no_data", "no_data", "ok", "no_data"], ["no_data", "ok", "ok", "no_data"])), 900);
  assert.equal(unwatched(up(["no_data", "no_data", "no_data"])), null);
  assert.equal(unwatched({ targets: [], bounds: [] }), null);
});

test("good for calls: words first, rounded down, and it says it is an estimate", () => {
  const calls = { good_pct: 99.96, mos: 4.384, measured_minutes: 7 * 1440 };
  assert.deepEqual([callsText(calls, 7).text, callsText(calls, 7).sub], ["Good for calls 99.9% of the time", "Estimate for voice calls · score (MOS) 4.4"]);
  assert.equal(callsText({ ...calls, good_pct: 100 }, 7).text, "Good for calls 100% of the time");
  assert.match(callsText({ ...calls, measured_minutes: 12 * 1440 }, 90).sub, /from 12 of 90 days measured$/);
  assert.match(callsText({ ...calls, measured_minutes: 300 }, 7).sub, /from 5 h measured$/);
  assert.equal(callsText({ good_pct: null }, 7), null);
  assert.equal(callsText(undefined, 7), null);
});
