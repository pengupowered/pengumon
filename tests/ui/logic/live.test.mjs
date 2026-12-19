// The live socket (js/live.js, live-delta.js) and the bus it publishes on: what reaches the cards from each message, a
// hidden tab, a gap, and a connection that dies. A stand-in socket and clock; the server's half of the delta stream is
// tests/test_live_delta.py, and a browser step reads the real one.
import { answered, dashboard, livePage, serve } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { beforeEach, mock, test } from "node:test";

const page = livePage("wsStatus", "wsText", "connBanner", "topbar");
serve(() => ({ body: {} }));

const sockets = [];
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.sent = []; this.closed = 0; sockets.push(this); }
  send(text) { this.sent.push(text); }
  close() { this.closed += 1; } // (a dead connection: nothing is ever said back)
  hear(data) { this.onmessage({ data: JSON.stringify(data) }); }
};
const { bus } = await dashboard("js/bus.js");
const { connectWebSocket } = await dashboard("js/live.js");
const { holdSignIn } = await dashboard("js/session.js");
let wentTo = null;
globalThis.location = { href: location.href, protocol: "http:", host: location.host, assign: (to) => { wentTo = to; } };

const count = (topic, options) => { const got = []; const off = bus.subscribe(topic, (v) => got.push(v), options); got.length = 0; return { got, off }; };
const hide = (hidden) => { document.hidden = hidden; document.dispatchEvent(new Event("visibilitychange")); };
const seconds = async (n) => { for (let i = 0; i < n; i++) { mock.timers.tick(1000); await answered(); } };

const FIXED = { name: "Router", address: "192.0.2.1", color: "#58a6ff" };
const target = (sent, window, more = FIXED) => ({ target_id: "router", sent, recent_latencies: window, ...more });
const tail = (sent, probes, drop, len) => ({ target_id: "router", sent, latency_tail: probes, latency_drop: drop, latency_len: len }); // delta and slim

let live;
beforeEach(() => { // a page that has just got its first message, and nothing left of the test before
  mock.timers.reset();
  mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: 1767225600_000 });
  hide(false);
  connectWebSocket();
  live = sockets.at(-1);
  live.onopen();
  live.hear({ timestamp: 1, diagnosis: { title: "All good", timestamp: 1 }, settings_revision: 4, targets: [target(3, [10, 11, 12])] });
});

test("a subscriber that throws does not stop the others, and a late one gets the last value at once", () => {
  const said = mock.method(console, "error", () => {});
  const order = [];
  bus.subscribe("boom", () => { throw new Error("planted"); });
  bus.subscribe("boom", (v) => order.push(v));
  bus.publish("boom", 1);
  bus.publish("boom", 2);
  bus.subscribe("boom", (v) => order.push(`late ${v}`));
  assert.deepEqual(order, [1, 2, "late 2"]);
  assert.match(said.mock.calls[0].arguments[0], /subscriber of "boom" threw: planted/);
  said.mock.restore();
});

test("what a message repeats is not published again; lists and the whole message are, every time", () => {
  const [verdict, revision, targets, message] = ["diagnosis", "settings_revision", "targets", "message"].map((t) => count(t));
  const say = (n, title) => live.hear({ timestamp: n, diagnosis: { title, timestamp: n }, settings_revision: 4, targets: [target(3 + n, [n])] });
  say(2, "All good");
  say(3, "All good"); // (only its timestamp moved)
  assert.deepEqual([verdict.got.length, revision.got.length, targets.got.length, message.got.length], [0, 0, 2, 2]);
  say(4, "Outage");
  assert.deepEqual(verdict.got.map((v) => v.title), ["Outage"]);
});

test("the socket sends only what is new; the cards get whole windows and whole targets", () => {
  assert.match(live.url, /^ws:\/\/pengumon\.test\/ws\?delta=1&slim=1$/);
  const { got } = count("targets");
  live.hear({ targets: [tail(5, [13, null], 1, 4)] });
  live.hear({ targets: [tail(6, [15], 0, 5)] });
  assert.deepEqual(got.map(([t]) => t), [target(5, [11, 12, 13, null]), target(6, [11, 12, 13, null, 15])]);
});

test("a message that does not follow is not shown: the page asks once for a full one and carries on from it", async () => {
  const { got } = count("targets");
  live.hear({ targets: [tail(9, [19], 0, 4)] }); // probes 4 to 8 are missing
  live.hear({ targets: [tail(10, [20], 0, 5)] });
  assert.deepEqual([got.length, live.sent], [0, ['{"resync":true}']]);
  live.hear({ targets: [target(11, [19, 20, 21])] });
  live.hear({ targets: [tail(12, [22], 1, 3)] });
  assert.deepEqual(got.map(([t]) => t.recent_latencies), [[19, 20, 21], [20, 21, 22]]);
  await seconds(5);
  assert.equal(live.closed, 0, "answered, so the socket stays");
});

test("a request for a full message that is never answered closes the socket", async () => {
  live.hear({ targets: [tail(9, [19], 0, 4)] });
  await seconds(5);
  assert.equal(live.closed, 1);
});

test("a hidden tab gets only what an alert needs; the newest message comes once when it shows", () => {
  const [message, targets, resumed] = ["message", "targets", "tab:resumed"].map((t) => count(t));
  const verdict = count("diagnosis", { every: true });
  hide(true);
  ["All good", "Outage", "Outage"].forEach((title, i) => live.hear({ timestamp: i + 2, diagnosis: { title }, targets: [target(4 + i, [i])] }));
  assert.deepEqual([message.got.length, targets.got.length], [0, 0]);
  assert.equal(verdict.got.filter((v) => v.title === "Outage").length, 1, "published when it changed, once");
  hide(false);
  assert.deepEqual([message.got.map((m) => m.timestamp), targets.got.length, resumed.got.map((r) => r.missed)], [[4], 1, [3]]);
  live.hear({ timestamp: 5, targets: [target(8, [9])] });
  assert.equal(message.got.length, 2, "and the feed goes on");
  verdict.off();
});

test("a connection that dies without a close: Stale, then a new socket, and live again", async () => {
  const opened = sockets.length;
  await seconds(5);
  assert.deepEqual([page.wsText.textContent, page.wsStatus.className], ["Live · 1 s", "live live-live"]);
  await seconds(3);
  assert.deepEqual([page.wsText.textContent, page.wsStatus.className], ["Stale", "live live-connecting"]);
  await seconds(3);
  assert.deepEqual([page.wsText.textContent, page.connBanner.hidden, live.closed], ["Reconnecting", false, 1]);
  await seconds(2);
  assert.equal(sockets.length, opened + 1);
  sockets.at(-1).onopen();
  assert.deepEqual([page.wsText.textContent, page.connBanner.hidden], ["Live · 1 s", true]);
  const { got } = count("message");
  live.hear({ timestamp: 99, targets: [] });
  assert.equal(got.length, 0, "what the old socket still says is ignored");
});

test("a quiet moment that ends takes Stale back", async () => {
  await seconds(8);
  assert.equal(page.wsText.textContent, "Stale");
  live.hear({ targets: [tail(4, [13], 0, 4)] });
  assert.equal(page.wsText.textContent, "Live · 1 s");
});

test("the sign-in ended (code 1008): not while this browser changes it, else to the sign-in page", async () => {
  let done;
  const changing = holdSignIn(() => new Promise((r) => { done = r; }));
  let opened = sockets.length;
  live.onclose({ code: 1008 });
  await seconds(2);
  assert.deepEqual([sockets.length, wentTo], [opened + 1, null]);
  done();
  await changing;
  opened = sockets.length;
  sockets.at(-1).onopen();
  sockets.at(-1).onclose({ code: 1008 });
  await seconds(3);
  assert.deepEqual([sockets.length, wentTo], [opened, "/login"]);
});
