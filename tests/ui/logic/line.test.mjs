// The line card's uncorrectable errors in words (DOCSIS).
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { default: docsis, burstText, errorsText, offText } = await dashboard("panels/line/docsis.js");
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

test("a burst that is over is named with its day, time and channels; the burst now shown is not named twice", () => {
  const now = Date.UTC(2026, 0, 15, 18, 0);
  const at = (hoursAgo, channels) => ({ ...snap, timestamp: now / 1000, last_error_burst: { at: now / 1000 - hoursAgo * 3600, errors: 900, channels } });
  assert.match(burstText(at(2, 1), now), /^Last burst: today .+, one channel\.$/);
  assert.match(burstText(at(23, 3), now), /^Last burst: yesterday .+, 3 channels\.$/);
  assert.match(burstText(at(2, null), now), /^Last burst: today [^,]+\.$/);
  assert.equal(burstText(at(0, 1), now), "");
  assert.equal(burstText(snap, now), "");
});

test("a channel outside the good range is named; more than two are counted", () => {
  const off = (n) => Array.from({ length: n }, (_, i) => ({ channel_id: 30 + i, frequency_mhz: 573, grades: { power: "good", snr: "warn" } }));
  assert.equal(offText(off(1), { good_low: 33 }).words, "channel 30 (573 MHz) SNR below the 33 dB warning line");
  assert.equal(offText(off(2), null).words, "channel 30 (573 MHz) SNR below its good range · channel 31 (573 MHz) SNR below its good range");
  assert.deepEqual(offText(off(3), null), { count: "3", words: " outside the good range" });
  assert.equal(offText(off(0), null), null);
});
