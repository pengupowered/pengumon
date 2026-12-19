// The line card's uncorrectable errors in words (DOCSIS).
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { default: docsis, errorsText } = await dashboard("panels/line/docsis.js");
const { device, snap } = docsis.sample;

test("a short burst: where, over what time, and that nothing was lost", () => {
  assert.equal(errorsText(snap, device).text, "Brief error burst on 1 channel (537 MHz) in the last 30 min, no measurable loss.");
});

test("no new errors are good, whatever the total since boot", () => {
  assert.deepEqual(errorsText({ ...snap, uncorrectables_recent: 0 }, device), { level: "good", text: "No new uncorrectable errors.", detail: "" });
});

test("only a critical grade makes the count serious", () => {
  const errors = (grade) => docsis.reader(device)({ ...snap, uncorrectables_recent: 1268769, grades: { ...snap.grades, uncorrectables: grade } }).errors;
  assert.deepEqual(["good", "warn", "critical"].map((g) => errors(g).serious), [false, false, true]);
  assert.match(errors("critical").note, /^Heavy error burst/);
  assert.equal(errors("critical").value, "1,268,769");
});

test("several channels: the count and the span of their frequencies", () => {
  assert.match(errorsText({ ...snap, errors_affected_channels: 32, errors_span_mhz: [405, 861], errors_probe_loss: true }, device).text,
    /on 32 channels \(405–861 MHz\) in the last 30 min, with packet loss on the line meanwhile\.$/);
});

test("a reading without errors draws no error bars; the next one with errors does", () => {
  const read = docsis.reader(device);
  assert.equal(read({ ...snap, timestamp: 1, uncorrectables_recent: 0 }).errors.bars, null);
  assert.deepEqual(read({ ...snap, timestamp: 2 }).errors.bars.values, [0, 12]);
});
