// The host services card: what it says about each service.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { cardStatus, present } = await dashboard("panels/services/model.js");

const NOW = 1767225600;
const UP = { id: "a", name: "App", status: "up", latency_ms: 12.4, error: null, check_url_display: "192.0.2.10:8080/health", open_url: null,
  last_checked: NOW - 12, since: NOW - 7200, last_ok: NOW - 12, incidents: [] };
const DOWN = { ...UP, id: "b", status: "down", latency_ms: 3, error: { kind: "refused", message: "connection refused (stopped or restarting)" }, last_ok: NOW - 660 };
const row = (service, open = []) => present([service], new Set(open), NOW).rows[0];

test("a degraded service is a warning, only a down one an outage", () => {
  const status = (...list) => cardStatus(list.map((s) => ({ status: s })));
  assert.equal(status("degraded", "up"), "warn");
  assert.equal(status("up", "unknown"), "good");
  assert.equal(status("degraded", "down"), "crit");
});

test("a service that answers: its word, its time, and since when", () => {
  const r = row(UP);
  assert.deepEqual([r.status.word, r.status.level, r.ms, r.reason], ["Up", "good", "12 ms", null]);
  assert.deepEqual(r.facts.map((f) => f.text), ["checked 12s ago", "up since 2.0h ago"]);
});

test("a service that is down: the reason instead of a time, and when it last answered", () => {
  const r = row(DOWN);
  assert.deepEqual([r.status.word, r.status.level, r.ms], ["Down", "crit", "–"]);
  assert.equal(r.reason.text, "connection refused (stopped or restarting)");
  assert.deepEqual(r.facts.map((f) => f.text), ["checked 12s ago", "failing since 2.0h ago", "last answered 11m ago"]);
});

test("a certificate: the days left, in color when they are few or none", () => {
  const fact = (certificate) => { const f = row({ ...UP, certificate }).facts.find((x) => x.key === "certificate"); return f && [f.text, f.level]; };
  assert.equal(fact(null), undefined);
  assert.deepEqual(fact({ status: "ok", days_left: 80 }), ["certificate: 80 days left", null]);
  assert.deepEqual(fact({ status: "expiring", days_left: 1 }), ["certificate: 1 day left", "warn"]);
  assert.deepEqual(fact({ status: "expiring", days_left: 0 }), ["certificate: less than a day left", "warn"]);
  assert.deepEqual(fact({ status: "expired", days_left: 0 }), ["certificate expired", "crit"]);
  assert.deepEqual(fact({ status: "expired", days_left: null, authority: true }), ["CA certificate expired", "crit"]);
});

test("a service not checked yet claims nothing", () => {
  const r = row({ ...UP, status: "unknown", latency_ms: null, last_checked: null, last_ok: null });
  assert.deepEqual([r.status.word, r.ms], ["Checking", "–"]);
  assert.deepEqual(r.facts.map((f) => f.text), ["not checked yet"]);
});

test("only an http or https address becomes a link", () => {
  for (const url of ["http://services.example.test:9000/app", "https://app.example.test/"]) assert.equal(row({ ...UP, open_url: url }).open.href, url);
  for (const url of [null, "", "javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "app.example.test"]) assert.equal(row({ ...UP, open_url: url }).open, null, String(url));
});

test("the outages are there only while History is open", () => {
  const service = { ...DOWN, incidents: [{ start_time: NOW - 600, resolved: false, duration_seconds: null, description: "no answer" },
    { start_time: NOW - 9000, resolved: true, duration_seconds: 300, description: "no answer" }] };
  assert.equal(row(service).outages, null);
  assert.equal(row(service).history.label, "History");
  assert.deepEqual(row(service, ["b"]).outages.map((o) => o.length), ["ongoing", "5m"]);
  assert.equal(row(service, ["b"]).history.label, "Hide history");
});

test("the summary counts the services that do not answer", () => {
  assert.equal(present([UP, DOWN], new Set(), NOW).summary, "1 of 2 not answering");
  assert.equal(present([UP, { ...UP, id: "c" }], new Set(), NOW).summary, "2 apps on this host");
});
