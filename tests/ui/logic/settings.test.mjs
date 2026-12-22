// The Settings page without the page: what its rows say, what is a change, what stops Save, and the sentences that follow
// the draft (what a speed test costs, what an interval means, what a lowered number deletes).
import { dashboard, livePage, serve } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

livePage("settingsPreview", "settingsPreviewDays");
const { open, schema, text } = await import("./settings-page.mjs");
const model = await dashboard("dialogs/settings/model.js");
const { rowHtml, speedEstimateRowHtml, speedMlabRowHtml, intervalEstimateRowHtml } = await dashboard("dialogs/settings/fields.js");
const { U } = await dashboard("dialogs/settings/ui.js");
const { loweredKinds, lowerText, retentionTableHtml } = await dashboard("dialogs/settings/storage.js");
const { conflictNames, problemList, problemSummary } = await dashboard("dialogs/settings/problems.js");
const { sectionHtml } = await dashboard("dialogs/settings/sections.js");

const LOSS = "classifier.consecutive_failures_for_incident";
const DAYS = "database.retention_days";
const spec = (key) => schema.settings.find((s) => s.key === key);
const LOSS_NAME = `${spec(LOSS).group}: ${spec(LOSS).label}`;
const row = (key) => text(rowHtml(spec(key), spec(key).section));

// ---------- a change, and what is none ----------

test("a change counts once, and typing the standard or the saved value back takes it out", () => {
  const { S, changeCount, setValue, valueOf } = open({ stored: { "line.down_mbps": 500 } });
  setValue(LOSS, 5);
  setValue(LOSS, 6);
  assert.deepEqual([changeCount(), valueOf(LOSS)], [1, 6]);
  setValue(LOSS, spec(LOSS).default);
  setValue("line.down_mbps", 500);
  assert.equal(changeCount(), 0);
  setValue("line.down_mbps", null);
  assert.deepEqual([S.draft.values, valueOf("line.down_mbps")], [{ "line.down_mbps": null }, spec("line.down_mbps").default], "a reset");
});

test("a row says Changed and offers Reset only when its value is not the standard one", () => {
  const { setValue } = open({ stored: { [LOSS]: spec(LOSS).default, [DAYS]: 30 } });
  assert.doesNotMatch(row(LOSS), /Changed|Saved|Reset/, "stored, as an import keeps it, but the same");
  assert.match(row(DAYS), /Changed .*Reset to standard/);
  assert.doesNotMatch(row(DAYS), /Unsaved/);
  setValue(DAYS, 14);
  assert.match(row(DAYS), /Changed .*Unsaved/);
});

test("a value set by the environment says so, names the variable, and no draft can change it", () => {
  const key = "server.log_level";
  const { changeCount, setValue } = open({ stored: { [key]: "DEBUG" }, env: [key] });
  setValue(key, "INFO");
  assert.equal(changeCount(), 0);
  assert.match(row(key), new RegExp(`From environment · ${spec(key).env}`));
  assert.doesNotMatch(row(key), /Reset|Changed/);
  assert.match(rowHtml(spec(key), "advanced"), /<(select|button)[^>]* disabled/);
});

test("every field the environment sets is locked, whatever kind of field it is", () => {
  open({ env: schema.settings.map((s) => s.key) });
  const kinds = new Set();
  for (const s of schema.settings) {
    const fields = rowHtml(s, s.section).match(/<(input|select|button)\b[^>]*>/g)?.filter((tag) => /data-(input|change|action)="settings(Edit|Choice)"/.test(tag)) ?? [];
    for (const field of fields) assert.match(field, / (disabled|readonly)\b/, s.key);
    if (fields.length) kinds.add(s.type);
  }
  for (const kind of ["boolean", "choice", "timezone", "theme", "time", "hours", "integer"]) assert.ok(kinds.has(kind), `a setting of the kind ${kind}`);
});

test("an older version or an imported file becomes a draft of only what differs", () => {
  const { S, applyDocument } = open({ stored: { [LOSS]: 5, [DAYS]: 30, "server.log_level": "DEBUG" }, env: ["server.log_level"] });
  applyDocument({ values: { [LOSS]: 5, "line.up_mbps": 40, "server.log_level": "INFO" }, lists: {} });
  assert.deepEqual(S.draft.values, { [DAYS]: null, "line.up_mbps": 40 }, "what the file does not have goes back to standard");
  applyDocument({ values: { [LOSS]: 5 }, kept: [DAYS] });
  assert.deepEqual(S.draft.values, {}, "a value the server refused keeps the current one");
});

test("a part changed elsewhere leaves the draft, is named with the value that was kept, and the rest stays", () => {
  const { S, dropConflicts, setValue } = open();
  setValue(LOSS, 5);
  setValue(DAYS, 14);
  S.server.values[LOSS] = { value: 8, stored: 8, source: "stored" };
  assert.deepEqual(conflictNames([LOSS]), [`${LOSS_NAME} (now 8 lost probes in a row)`]);
  assert.deepEqual([dropConflicts([LOSS, "line.up_mbps"]), S.draft.values], [[LOSS], { [DAYS]: 14 }]);
});

// ---------- what may be typed ----------

test("what is typed must fit the setting's kind and range, in its own unit", () => {
  const say = (key, typed) => model.problem(spec(key), typed);
  assert.deepEqual([say(DAYS, "0"), say(DAYS, "abc"), say(DAYS, "1.5"), say(DAYS, ""), say(DAYS, "5")],
    [`Enter a value from ${spec(DAYS).min} to ${spec(DAYS).max} ${spec(DAYS).unit}.`, "Enter a number.", "Enter a whole number.", "Enter a value.", ""]);
  assert.deepEqual([say("speedtest.window_start", "25:00"), say("speedtest.window_start", "22:00"), say("speedtest.window_start", "")], ["Enter a time as HH:MM.", "", ""]);
  const percent = { type: "number", unit: "%", scale: 100, min: 0.01, max: 1 };
  assert.deepEqual([model.problem(percent, "150"), model.parse(percent, "15"), model.fmt(percent, 0.15)], ["Enter a value from 1 to 100 %.", 0.15, "15 %"]);
});

test("a choice made of numbers stays a number", () => {
  const down = spec("speedtest.download_mb");
  assert.deepEqual([model.choiceFor(down, "50"), model.choiceFor(down, "51"), model.problem(down, "51")], [50, undefined, "Pick one of the choices."]);
  assert.equal(model.choiceFor(spec("speedtest.provider"), "mlab"), "mlab");
});

test("the speed test's interval: any whole number of hours, days or weeks, in the largest unit that fits", () => {
  const shown = (hours) => { const { count, unit } = model.splitHours(hours); return `${count} ${unit}`; };
  assert.deepEqual([24, 36, 48, 168, 336, 720].map(shown), ["1 days", "36 hours", "2 days", "1 weeks", "2 weeks", "30 days"]);
  assert.deepEqual([1, 24, 36, 336].map(model.hoursText), ["1 hour", "1 day", "36 hours", "2 weeks"]);
  const { max } = spec("speedtest.interval_hours");
  const read = (count, unit) => { const r = model.readHours(count, unit, max); return r.problem ?? r.stored; };
  assert.deepEqual([read("2", "weeks"), read("14", "days"), read("36", "hours")], [336, 336, 36]);
  assert.deepEqual([read("0", "hours"), read("400", "days"), read("1.5", "days"), read("", "days"), read("x", "days")],
    ["Enter from 1 hour to 365 days.", "Enter from 1 hour to 365 days.", "Enter a whole number.", "Enter a value.", "Enter a number."]);
});

test("what stops Save is named by the page's own words, the settings first", () => {
  const { S } = open({ lists: { services: [{ id: "extra", name: "Extra app" }] } });
  S.errors = { "lists.services[0].timeout_seconds": "must be at least 0.5 s" };
  assert.equal(problemSummary(problemList()), "1 problem: Host app checks: Extra app: must be at least 0.5 s.");
  S.invalid[LOSS] = "Enter a number.";
  assert.equal(problemSummary(problemList()), `2 problems: ${LOSS_NAME}: Enter a number; Host app checks: Extra app: must be at least 0.5 s.`);
  assert.deepEqual(problemList().map((p) => p.key ?? `${p.list} ${p.i}`), [LOSS, "services 0"], "where each is, for Go to the first");
});

// ---------- the sentences that follow the draft ----------

test("what a month of speed tests uses, and when the limit stops them", () => {
  const { setValue } = open({ stored: { "speedtest.monthly_cap_mb": 2000 } });
  const say = (hours, down, up) => { setValue("speedtest.interval_hours", hours); setValue("speedtest.download_mb", down); setValue("speedtest.upload_mb", up); return text(speedEstimateRowHtml()); };
  assert.equal(say(24, 25, 10), "About 1.1 GB a month (daily, 25 MB down + 10 MB up).");
  assert.equal(say(6, 25, 10), "About 4.2 GB a month (every 6 hours, 25 MB down + 10 MB up); the 2,000 MB limit stops tests after about day 15.");
  assert.equal(say(6, 100, 10), "About 13.2 GB a month (every 6 hours, 100 MB down + 10 MB up); the 2,000 MB limit stops tests after about day 5.");
  setValue("speedtest.monthly_cap_mb", 0);
  assert.equal(say(1, 10, 5), "About 10.8 GB a month (hourly, 10 MB down + 5 MB up).", "no limit, no clause");
  assert.equal(say(24, 10, 5), "About 450 MB a month (daily, 10 MB down + 5 MB up).");
  assert.equal(say(168, 10, 5), "About 64 MB a month (weekly, 10 MB down + 5 MB up).");
  assert.equal(say(720, 10, 5), "About 15 MB a month (every 30 days, 10 MB down + 5 MB up).");
});

test("M-Lab's privacy note is there while M-Lab is the choice", () => {
  const { setValue } = open();
  assert.match(speedMlabRowHtml(), /data-inactive/);
  setValue("speedtest.provider", "mlab");
  assert.doesNotMatch(speedMlabRowHtml(), /data-inactive/);
  assert.match(text(speedMlabRowHtml()), /M-Lab publishes every result, with your public IP address, as open data\./);
  assert.match(row("speedtest.provider"), /publishes your IP address/, "its choice says it too");
});

test("what a probe interval means for the rules, the drops it misses, and its cost", () => {
  const probing = { hops: 6, hop_bytes_per_round: 976, dns_lookup_bytes: 150, sample_bytes: 26 };
  const { setList, setValue } = open({ probing });
  setList("dns_probes", [{ id: "a", enabled: true }, { id: "b", enabled: true }, { id: "c", enabled: false }]);
  const lines = () => [...intervalEstimateRowHtml().matchAll(/<span class="set-line">(.*?)<\/span>/g)].map((m) => text(m[1]));
  assert.deepEqual(lines(), ["At 1 s: outages open after about 15 s, latency incidents after about 2 min. Drops shorter than about 1 s may go unseen.",
    "Costs about 3.3 GB of internet traffic a month and 18 MB of storage a day (the 7 days of raw samples), from the 6 hops and 2 DNS lookups now set."]);
  assert.match(row(LOSS), /3 s at a 1 s interval/);
  setValue("prober.interval_seconds", 10);
  assert.deepEqual(lines().map((l) => l.replace(/ \(the 7.*/, "")), ["At 10 s: outages open after about 30 s, latency incidents after about 2 min. Drops shorter than about 10 s may go unseen.",
    "Costs about 330.7 MB of internet traffic a month and 1.8 MB of storage a day"]);
  assert.match(row(LOSS), /30 s at a 10 s interval/);
  setValue(LOSS, 5);
  setValue("prober.interval_seconds", 60);
  assert.match(lines()[0], /^At 60 s: outages open after about 5 min, latency incidents after about 10 min\./);
});

test("the DNS lookups' interval must fit the probes'", () => {
  const { setValue } = open();
  const said = (dns) => { setValue("prober.dns_interval_seconds", dns); return row("prober.dns_interval_seconds"); };
  setValue("prober.interval_seconds", 10);
  assert.match(said(5), /cannot run more often than the probes \(every 10 s\)/);
  assert.doesNotMatch(said(30), /cannot run|must run every/);
  setValue("prober.interval_seconds", 60);
  assert.match(said(30), /cannot run more often/);
  assert.match(model.dnsIntervalProblem(2, 5), /every whole multiple of the probe interval \(2 s\)/);
  assert.equal(model.dnsIntervalProblem(10, null), "", "with every probe round");
});

// ---------- Retention: the disk table ----------

const MB = 1e6;
const kind = (id, name, bytes, stored, perDay, fixed = 0, tiered = false) => ({ id, label: id, setting: name && `database.${name}_retention_days`, bytes: bytes * MB, days_stored: stored, per_day: perDay * MB, fixed: fixed * MB, tiered });
const openRetention = () => {
  const store = open();
  U.storage = { file_bytes: 500 * MB, wal_bytes: 0, disk: { free: 5e11 }, kinds: [
    kind("full", null, 440, 41, 60, 440), kind("latency", "latency", 4, 41, 0.1, 3, true), kind("router", "router", 20, 100, 0.2, 6, true),
    kind("mesh", "mesh", 1, 10, 0.1, 3, true), kind("line", "line", 2, 20, 0.1), kind("traffic", "traffic", 0.4, 4, 0.1),
    kind("speedtest", "speedtest", 0.02, 7, 0.001), kind("incident", "incident", 3, 75, 0.04), kind("other", null, 0.2, 0, 0, 0.2)] };
  return store;
};
// {kind: [Keep, Now, When full, Change]}
const table = () => Object.fromEntries([...retentionTableHtml().matchAll(/<tr[^>]*data-kind="(\w+)">(.*?)<\/tr>/gs)].map(([, id, cells]) => [id, [...cells.matchAll(/<td[^>]*>(.*?)<\/td>/gs)].map((c) => text(c[1]))]));

test("the disk table: what each kind holds now and when its history is full", () => {
  openRetention();
  const t = table();
  assert.deepEqual(Object.keys(t), ["full", "latency", "router", "mesh", "line", "traffic", "speedtest", "incident", "other", "total"]);
  assert.deepEqual(t.router, ["180 days (100 of 180 days stored)", "20 MB", "36 MB", "—"], "its fixed part and 150 days more");
  assert.deepEqual([t.full, t.total.slice(1)], [["7 / 7 / 30 days, fixed", "440 MB", "440 MB", "—"], ["471 MB", "556 MB", "—"]]);
  assert.match(text(retentionTableHtml()), /Disk: 500 MB now · 500 GB free on its disk/);
});

test("the disk table follows the numbers, and Save asks before one deletes data", () => {
  const { setValue } = openRetention();
  setValue("database.latency_retention_days", 365);
  assert.deepEqual([table().latency.slice(2), loweredKinds()], [["37 MB", "+19 MB"], []], "a raised number deletes nothing");
  setValue("database.incident_retention_days", 0);
  assert.equal(table().incident[2], "grows ~15 MB a year");
  assert.match(table().total[2], /incidents without end/);
  openRetention().setValue("database.router_retention_days", 90);
  assert.deepEqual([table().router.slice(2), table().total[3]], [["18 MB", "frees 2 MB"], "frees 2 MB"]);
  assert.equal(lowerText(loweredKinds()), "Deletes about 2 MB of router history older than 90 days at the next hourly cleanup. This can't be undone.");
});

test("Retention offers one number per kind of data; the fixed full detail is under Advanced", () => {
  open();
  const keys = (id) => [...sectionHtml(schema.sections.find((s) => s.id === id)).matchAll(/class="set-row" data-key="(database\.[^"]+)"/g)].map((m) => m[1].replace(/database\.|_?retention_days/g, "")).join();
  assert.equal(keys("retention"), "latency,router,mesh,line,traffic,speedtest,incident");
  assert.equal(keys("advanced"), ",slot,rollup");
});

test("every Advanced setting is in one of its groups", () => {
  open();
  const html = sectionHtml(schema.sections.find((s) => s.id === "advanced"));
  const wanted = schema.settings.filter((s) => s.section === "advanced").map((s) => s.key).sort();
  assert.ok(wanted.length > 30 && wanted.every((k) => schema.settings.find((s) => s.key === k).group), "no setting without a group");
  assert.deepEqual([...html.matchAll(/class="set-row[^"]*" data-key="([^"]+)"/g)].map((m) => m[1]).sort(), wanted);
  const counts = [...html.matchAll(/(\d+) settings?<\/span><\/summary>/g)].map((m) => +m[1]);
  assert.equal(counts.reduce((a, b) => a + b, 0), wanted.length);
});

// ---------- the preview of changed rules ----------

test("an outage that opens differently says only what differs", async () => {
  const { setValue } = open();
  setValue(LOSS, 4);
  const at = 1767225610;
  const job = { state: "done", recorded: 2, notes: [], current: { incidents: 2, alerts: null }, draft: { incidents: 1, alerts: null }, changes: [
    { in: "changed", kind: "local_down", severity: "critical", start: at + 8, end: null, was_start: at, was_end: null, was_severity: "critical" },
    { in: "changed", kind: "gateway_slow", severity: "warning", start: at + 3605, end: at + 4000, was_start: at + 3600, was_end: at + 3900, was_severity: "warning" }] };
  serve((path) => ({ body: path === "/api/settings/preview" ? { id: "p1" } : job }));
  const preview = await dashboard("dialogs/settings/preview.js");
  await preview.runPreview("7");
  for (let i = 0; i < 40 && !/would have had/.test(preview.previewHtml()); i++) await new Promise((r) => setTimeout(r, 50));
  const items = [...preview.previewHtml().matchAll(/<li>(.*?)<\/li>/g)].map((m) => m[1]);
  assert.deepEqual(items, ["local down: opens 8 s later with the draft; still going on.", "gateway slow: opens 5 s later with the draft; 5 min now, 7 min with the draft."]);
  assert.match(text(preview.previewHtml()), /the last 7 days would have had 1 incident instead of 2/);
  assert.match(text(preview.previewHtml()), /Pengumon recorded 2 incidents in that time\. That number is not comparable/);
  setValue(LOSS, 6);
  assert.match(preview.previewHtml(), /Out of date/);
  await preview.runPreview('7"><b>x</b>');
  assert.match(preview.previewHtml(), /Enter a whole number of days from 1 to 7\./);
  assert.doesNotMatch(preview.previewHtml(), /<b>x/, "what is typed comes back as text");
  preview.stopPreview();
});
