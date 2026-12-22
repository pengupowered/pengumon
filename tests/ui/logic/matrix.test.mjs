// The one line of a folded Hop details card.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { summary } = await dashboard("panels/matrix/fold.js");
const { fixture } = await dashboard("panels/matrix/model.js");
const row = (label, level = "good", pct = 0) => ({ label, loss: { level, pct } });
const calm = [row("Router"), row("Gateway"), row("Internet")];

test("the folded card says that all is well, and does not call a silent hop trouble", () => {
  assert.deepEqual(summary(calm), { text: "3 targets · all answering, no loss", level: "good" });
  assert.deepEqual(summary([...calm, row("ISP hop 2", "unknown", 100)]), { text: "4 targets · no loss, 1 without a ping answer", level: "good" });
});

test("the folded card names the hop in trouble: down before loss, the worst loss first", () => {
  assert.deepEqual(summary([...calm, row("ISP hop 1", "warn", 1.7)]), { text: "4 targets · 1 losing probes: ISP hop 1 at 1.7%", level: "warn" });
  assert.equal(summary([...calm, row("ISP hop 1", "warn", 1.7), row("Internet (IPv6)", "warn", 12)]).text, "5 targets · 2 losing probes, worst Internet (IPv6) at 12%");
  assert.deepEqual(summary([...calm, row("ISP hop 1", "crit", 100), row("DNS lookup 1", "crit", 100), row("ISP hop 2", "warn", 5)]),
    { text: "6 targets · 2 down: ISP hop 1 and 1 more, 1 losing probes", level: "crit" });
});

test("the real rows carry what the line needs", () => {
  assert.deepEqual(summary(fixture().rows), { text: "3 targets · 1 losing probes: DNS lookup 1 at 1.7%", level: "warn" });
});
