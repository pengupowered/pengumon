// What the page says of the two quieter verdicts: minor incidents (one internet server, or IPv6 only, while the rest
// answers: milder than a warning, named plainly, never an outage) and brief losses (counted, not listed).
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { minorTitle } = await dashboard("js/roles.js");
const { levelOfIncident, statusWord, titleOf } = await dashboard("panels/incidents/incidents.js");
const { present } = await dashboard("panels/incidents/model.js");
const { presentBrief } = await dashboard("panels/incidents/spikes.js");
const { pathNodes } = await dashboard("js/path.js");
const report = await dashboard("panels/report/model.js");
const { intervalLines } = await dashboard("dialogs/settings/model.js");

const minor = { id: 1, kind: "server_outage", minor: true, expected: false, severity: "warning", cause: "internet", title: "Quad9 Not Answering", affected_targets: ["c"],
  description: "", start_time: Date.now() / 1000 - 900, end_time: Date.now() / 1000 - 600, duration_seconds: 300, loss_seconds: 300 };

test("a minor incident is its own mild level and word, under a plain name", () => {
  assert.deepEqual([levelOfIncident(minor), statusWord(minor), titleOf(minor)], ["minor", "Minor", "One internet server is not answering"]);
  assert.equal(levelOfIncident({ ...minor, minor: false }), "warn");
  assert.equal(minorTitle({ ...minor, affected_targets: ["a", "b"] }), "Some internet servers are not answering");
  assert.equal(minorTitle({ title: "A and B Not Answering" }), "Some internet servers are not answering");
  assert.equal(minorTitle({ kind: "ipv6_outage", title: "IPv6 Not Working, IPv4 Is Fine" }), "IPv6 is not working; IPv4 is");
  assert.equal(minorTitle({ title: "IPv6 Packet Loss, IPv4 Is Fine" }), "IPv6 is losing packets; IPv4 is not");
});

test("the list and the timeline show it so, and the filter finds it by its plain name", () => {
  const state = { all: [minor], query: "one internet", pageSize: 10, page: 1, showExpected: false, window: null, totals: null, more: false, loading: false, oldest: null, outages: [], spikes: null, brief: null };
  const vm = present(state, Date.now());
  const [row] = vm.list.rows;
  assert.deepEqual([row.title, row.status.level, row.status.word, row.cause], ["One internet server is not answering", "minor", "Minor", "Internet"]);
  assert.deepEqual(vm.timeline.lanes[0].bars.map((b) => b.level), ["minor"]);
});

const answer = (extra = {}) => ({ window_start: 0, window_end: 7 * 86400, incident_after_seconds: 15, count: 4, during_burst: 1, by_stage: [{ stage: "line", count: 3 }, { stage: "dns", count: 1 }],
  days: [{ day: "2026-01-05", count: 1, during_burst: 1, hours: 24, partial: false }, { day: "2026-01-06", count: 3, during_burst: 0, hours: 24, partial: false }], ...extra });

test("the brief losses' line: count, today, main stage and how many came while the home's traffic was high", () => {
  const b = presentBrief(answer());
  assert.deepEqual([b.title, b.summary, b.where], ["Brief losses (< 15 s):", "4 in 7 days · 3 today", "mostly on the line · 1 while your traffic was high"]);
  assert.equal(b.bars[0].tip, "Mon Jan 5 · 1 brief loss · 1 while your traffic was high");
  assert.equal(b.bars[1].tip, "Tue Jan 6 · 3 brief losses");
  assert.equal(presentBrief(answer({ during_burst: 0, count: 0, by_stage: [] })).summary, "No brief losses in this range");
});

test("with the rule off the line goes, unless the range still holds some", () => {
  assert.equal(presentBrief(answer({ incident_after_seconds: 0, count: 0, by_stage: [] })), null);
  assert.equal(presentBrief(answer({ incident_after_seconds: 0 })).title, "Brief losses:");
  assert.equal(presentBrief(null), null);
});

const target = (id, status, extra = {}) => ({ target_id: id, name: id.toUpperCase(), category: "public", address: `192.0.2.${id.charCodeAt(0)}`, enabled: true, status,
  group: "internet", recent_latencies: status === "down" ? [null, null] : [12, 12], loss_pct: status === "down" ? 100 : 0, loss_recent_pct: status === "down" ? 100 : 0, ...extra });
const node = (targets, kind = "Internet") => pathNodes(targets).filter((n) => n.label === kind)[0];

test("one silent server leaves the Internet node gray with no loss; half or more than half is not minor", () => {
  const one = node([target("a", "up"), target("b", "up"), target("c", "down")]);
  assert.deepEqual([one.level, one.loss, one.note.text], ["minor", null, "1 of 3 not answering"]);
  assert.deepEqual([node([target("a", "up"), target("b", "down"), target("c", "down")]).level, node([target("a", "down"), target("b", "down")]).level], ["warn", "crit"]);
  assert.equal(node([target("a", "up"), target("b", "up")]).level, "good");
  assert.equal(node([target("a", "up"), target("b", "degraded"), target("c", "up")]).level, "warn");
});

test("IPv6 failing while IPv4 works is no outage of the IPv6 node; with IPv4 down it is", () => {
  const v6 = [target("x", "down", { group: "internet_v6" }), target("y", "down", { group: "internet_v6" })];
  const fine = node([target("a", "up"), target("b", "up"), ...v6], "Internet (IPv6)");
  assert.deepEqual([fine.level, fine.loss, fine.note.text], ["minor", null, "IPv6 is failing; IPv4 works"]);
  assert.equal(node([target("a", "down"), target("b", "down"), ...v6], "Internet (IPv6)").level, "crit");
});

test("the Reliability card: brief losses per day beside the spikes, and what is left out", () => {
  const vm = report.fixture();
  assert.equal(vm.brief.title, "Brief losses per day · 1 while your traffic was high");
  assert.deepEqual(vm.brief.bars.map((b) => b.count), [1, 0, 3]);
  assert.match(vm.excluded, /^1 expected busy-line event .* 2 minor incidents not counted \(one internet server or IPv6 only/);
});

test("Settings: an outage opens after the longer of its probes and the loss wait", () => {
  const line = (lossAfter) => intervalLines(1, null, 0, null, { outage: 3, latency: 3, latencyAfter: 120, lossAfter })[0];
  assert.match(line(15), /outages open after about 15 s,/);
  assert.match(line(0), /outages open after about 3 s,/);
});
