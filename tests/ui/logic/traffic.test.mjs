// The Internet use card: hours and days with nothing stored are never shown as 0.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { dayNotes, dayWords, daysOf, foldApps, gapNotes, hoursOf } = await dashboard("panels/traffic/model.js");

const hour = (i, bytes) => ({ hour: 1767225600 + i * 3600, down: bytes, up: bytes });
const day = (over) => ({ day: "2026-11-11", start: 0, end: 86400, hours: 24, stored: 24, down: 5, up: 1, ...over });

test("hours after the newest stored one are not published yet, earlier holes have no data", () => {
  const h = hoursOf([hour(0, 1), hour(1, null), hour(2, 1), hour(3, null)], 0);
  assert.deepEqual(h.gaps, [null, "nodata", null, "unpublished"]);
  assert.deepEqual(h.down, [1, null, 1, null]);
  assert.deepEqual(gapNotes(h).map((n) => n.key), ["unpublished", "nodata"]);
});

test("an hour with no traffic is a 0, not a gap", () => {
  const h = hoursOf([hour(0, 0), hour(1, 1)], 0);
  assert.deepEqual([h.down, h.gaps], [[0, 1], [null, null]]);
});

test("a day is named by its date, in any time zone of the browser", () => {
  assert.equal(dayWords("2026-11-11"), "Nov 11");
  assert.match(dayWords("2026-11-11", true), /^Wed/);
});

test("a day with hours missing says how many were stored", () => {
  const rows = [day({ stored: 20 })];
  assert.match(daysOf(rows).titles[0], /20 of 24 hours stored/);
  assert.deepEqual(dayNotes(rows).map((n) => n.key), ["partial"]);
  assert.deepEqual(dayNotes([day()]), []);
});

test("app names that say nothing are one Other / encrypted row with its parts", () => {
  const app = (name, down) => ({ app: name, down, up: 1 });
  const { named, other } = foldApps([app("SSL/TLS", 80), app("Netflix", 50), app("General", 20), app("QUIC", 10), app("DTLS", 5)]);
  assert.deepEqual(named.map((a) => a.app), ["Netflix", "DTLS"]);
  assert.deepEqual([other.app, other.down, other.up, other.parts.map((a) => a.app)], ["Other / encrypted", 110, 3, ["SSL/TLS", "General", "QUIC"]]);
  assert.equal(foldApps([app("Netflix", 1)]).other, null);
});
