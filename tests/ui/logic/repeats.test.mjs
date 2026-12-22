// The times that repeat (panels/incidents/repeats.js: the note, the tag, the filter by a time's incidents, hide and show) and the
// sentence of When it breaks (panels/heat/model.js), which may be quoted to the provider.
import { answered, dashboard, serve } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const repeats = await dashboard("panels/incidents/repeats.js");
const { present } = await dashboard("panels/incidents/model.js");
const heat = await dashboard("panels/heat/model.js");

const now = new Date(2026, 11, 20, 12).getTime();
const at = (daysAgo, hour = 5, minute = 52) => new Date(2026, 11, 20 - daysAgo, hour, minute).getTime() / 1000;
const inc = (id, start, extra = {}) => ({ id, kind: "isp_loss", expected: false, severity: "warning", cause: "line", title: `Loss ${id}`, description: "", affected_targets: [], start_time: start, end_time: start + 20, duration_seconds: 20, loss_seconds: 5, ...extra });
const known = (extra = {}) => ({ id: "292-2", time: "04:52", rhythm: "every second day", text: "a short loss while a device at home (speaker) uploads heavily; probably not your provider.", seen_text: "Seen 3 of the last 3 expected days",
  first_at: at(4), last_at: at(0), incident_ids: [1, 3, 5], brief_losses: 0, hidden: false, ...extra });
const state = (extra = {}) => ({ all: [inc(1, at(0)), inc(2, at(0, 3)), inc(3, at(2)), inc(4, at(3)), inc(5, at(4))], repeats: [known()], query: "", pageSize: 10, page: 1, showExpected: false, window: null, totals: null, more: false, loading: false,
  oldest: null, outages: [], spikes: null, brief: null, ...extra });
const tagged = (vm) => vm.list.rows.filter((r) => r.repeats).map((r) => r.id);

test("the note says what repeats, how often it was seen and when last, and offers its incidents", () => {
  const { items: [n], hidden } = present(state(), now).repeats;
  assert.deepEqual([n.lead, n.sub, n.show.label, n.hide.label, hidden], ["04:52, every second day:", "Seen 3 of the last 3 expected days · last today", "Show the 3", "Hide this", null]);
  const sub = (extra) => repeats.present([known(extra)], now).items[0];
  assert.match(sub({ last_at: at(1) }).sub, /last yesterday$/);
  assert.match(sub({ last_at: at(6) }).sub, /last Dec 14$/);
  assert.match(sub({ brief_losses: 4 }).sub, / · 4 too brief for the list$/);
  assert.equal(sub({ incident_ids: [] }).show, null);
  assert.equal(repeats.present([], now), null);
});

test("its incidents carry the tag, an outage when one of its drops does, and hiding it takes the note and the tags away", () => {
  assert.deepEqual(tagged(present(state(), now)), [1, 3, 5]);
  const outages = [{ id: 1, start_time: at(0, 3), duration_seconds: 9000, down_seconds: 0, drops: 2, severity: "warning", places: ["line"], title: "Loss", incident_ids: [1, 2] }];
  assert.deepEqual(tagged(present(state({ outages }), now)), ["o1", 3, 5]);
  const vm = present(state({ repeats: [known({ hidden: true })] }), now);
  assert.deepEqual([tagged(vm), vm.repeats.items, vm.repeats.hidden.text], [[], [], "1 repeating time hidden."]);
});

test("Show the 3 lists exactly them, whatever else happened between", () => {
  const r = known();
  const vm = present(state({ window: { start: r.first_at, end: r.last_at, label: "x", ids: new Set(r.incident_ids) } }), now);
  assert.deepEqual([vm.list.rows.map((x) => x.id), vm.window.found, vm.timeline.window], [[1, 3, 5], "3 incidents", null]);
});

test("hide and show go to the server; a refusal changes nothing", async () => {
  const asked = [];
  let refuse = false;
  serve((path, options) => {
    if (path === "/api/repeats") return { body: { repeats: [known()] } };
    asked.push(`${options?.method} ${path}`);
    return refuse ? { status: 401, body: { detail: "no" } } : { body: { hidden: [] } };
  });
  await repeats.loadRepeats(true);
  await answered();
  await repeats.hideRepeats(["292-2"], true);
  assert.equal(repeats.repeatData()[0].hidden, true);
  refuse = true;
  await assert.rejects(repeats.hideRepeats(["292-2"], false));
  assert.equal(repeats.repeatData()[0].hidden, true);
  assert.deepEqual(asked, ["PUT /api/repeats/292-2/hidden", "DELETE /api/repeats/292-2/hidden"]);
});

// ---------- When it breaks ----------

const grid = (cells, past = cells, extra = {}) => {
  const make = (list) => { const rows = Array.from({ length: 8 }, () => Array(24).fill(0)); list.forEach(([d, h, n]) => { rows[d][h] = n; }); return rows; };
  const start = Date.UTC(2026, 11, 13) / 1000;
  return { days: Array.from({ length: 8 }, (_, i) => `2026-12-${13 + i}`), weekdays: [6, 0, 1, 2, 3, 4, 5, 6], day_starts: Array.from({ length: 9 }, (_, i) => start + i * 86400), hour_starts: Array(8).fill(null),
    start, end: start + 7 * 86400, sent: make([]).map((r) => r.map(() => 3600)), lost: make(cells), lost_past_home: make(past), loss_pct: make([]), ...extra };
};
const says = (g) => { const vm = heat.present(g, g.end); return vm.insight?.text ?? vm.insight; };
const evenings = [1, 2, 3, 4, 5].map((d) => [d, 20, 40]);

test("loss on several evenings is worth naming to the provider", () => {
  assert.equal(says(grid(evenings)), "100% of the lost probes fall between 17:00 and 21:00, on 5 days in the last 7 days. Worth naming when you call the provider.");
});

test("loss that began at the router or gateway is not told to the provider", () => {
  assert.equal(says(grid(evenings, [])), "The packet loss of the last 7 days began at your own router or gateway, not at the provider.");
  assert.match(says(grid([...evenings, [0, 3, 500]], evenings)), /^100% of the loss past your own router and gateway falls between 17:00 and 21:00, on 5 days /);
});

test("a day counts only with a real share, and one bad day or two are no pattern", () => {
  const crumbs = [0, 2, 3, 4, 5].map((d) => [d, 20, 2]);
  assert.match(says(grid([[1, 20, 400], ...crumbs])), /, on 1 day in the last 7 days\. Too few days to call it a pattern\.$/);
  assert.match(says(grid([[1, 20, 400], [2, 20, 40], [3, 20, 40]])), /, on 3 days in the last 7 days\. Most of it came on one day: no pattern\.$/);
  const spread = [0, 4, 8, 12, 16, 20].flatMap((h) => [1, 2, 3, 4].map((d) => [d, h, 20 + (h === 20 ? 1 : 0)]));
  assert.doesNotMatch(says(grid(spread)), /provider/);
});

test("a folded grid (more than 31 days) counts weekdays", () => {
  const week = (g) => ({ ...g, fold: "weekday", days: 90, weekdays: [0, 1, 2, 3, 4, 5, 6], lost: g.lost.slice(0, 7), lost_past_home: g.lost_past_home.slice(0, 7), sent: g.sent.slice(0, 7), loss_pct: g.loss_pct.slice(0, 7) });
  assert.equal(says(week(grid(evenings))), "100% of the lost probes fall between 17:00 and 21:00, on 5 of 7 weekdays (by weekday and hour, last 90 days). Worth naming when you call the provider.");
  assert.match(says(week(grid([[1, 20, 400], [2, 20, 40], [3, 20, 40]]))), / Most of it came on one weekday: no pattern\.$/);
});
