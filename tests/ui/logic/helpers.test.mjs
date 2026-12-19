// The helpers the cards share, against odd input: a key given twice, names that every object has, text where a number
// belongs, probes that do not fall on whole seconds.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const { kit } = await dashboard("js/cards.js");
const { registerActions } = await dashboard("js/dispatch.js");
const { numText } = await dashboard("js/escape.js");
const { roundKeys, shortLabels, wholeEdges } = await dashboard("js/path.js");

test("an action may have a name that every object has, but not one that is taken", () => {
  registerActions("click", { constructor: () => {}, toString: () => {} });
  assert.throws(() => registerActions("click", { toString: () => {} }), /already registered/);
});

test("only a number is written as a number", () => {
  assert.deepEqual(["<img>", " ", null, "12.50", 3].map(numText), ["", "", "", "12.5", "3"]);
});

test("a hop whose category is a name every object has is labeled by its own name", () => {
  const label = (category) => shortLabels([{ id: "x", category, name: "Odd", address: "192.0.2.1", enabled: true }]).x;
  assert.deepEqual([label("__proto__"), label("constructor")], ["Odd", "Odd"]);
});

test("a keyed list: two rows with one key are two rows, and a kept row is the same element", () => {
  const box = { children: [], insertBefore(node, before) { node.remove(); box.children.splice(before ? box.children.indexOf(before) : box.children.length, 0, node); } };
  const row = (item) => ({ dataset: {}, text: item.t, querySelectorAll: () => [], contains: () => false,
    remove() { box.children = box.children.filter((c) => c !== this); }, replaceWith(fresh) { box.children[box.children.indexOf(this)] = fresh; } });
  const draw = (...items) => { kit.list(box, items.map(([k, t]) => ({ k, t })), { key: (i) => i.k, render: row }); return box.children.map((c) => c.text).join(); };
  assert.equal(draw(["a", "one"], ["a", "two"]), "one,two");
  const [first] = box.children;
  assert.equal(draw(["b", "new"], ["a", "one"]), "new,one", "no orphan is left");
  assert.equal(box.children[1], first);
  assert.equal(draw(["a", "changed"], ["b", "new"]), "changed,new");
});

test("stored probes are grouped by probe round, not by whole second", () => {
  // 3 targets 25 ms apart in rounds that drift from .40 past .50 of a second, one answer late in round 7
  const probes = Array.from({ length: 20 }, (_, round) => [0, 0.025, 0.05].map((o, i) => ({ round, ts: 1000.4 + round * 1.01 + o + (round === 7 && i === 2 ? 0.12 : 0) }))).flat();
  const keys = roundKeys(probes.map((p) => p.ts));
  const groups = Map.groupBy(probes, (p) => keys.get(p.ts));
  assert.equal(groups.size, 20);
  groups.forEach((g) => assert.deepEqual([g.length, new Set(g.map((p) => p.round)).size], [3, 1]));
  assert.equal(new Set(roundKeys(Array.from({ length: 60 }, (_, i) => 2000 + i * 0.025)).values()).size, 2, "60 targets over 1.5 s");
});

test("a stored window's torn edges are left out, a real gap in the middle is kept", () => {
  const ids = ["router", "gateway", "internet"];
  const row = (...missing) => Object.fromEntries(ids.filter((id) => !missing.includes(id)).map((id) => [id, 1]));
  const times = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
  const kept = (rowAt, ...more) => wholeEdges(times, rowAt, ...more).join();
  const torn = { 1: row("router"), 9: row("router", "gateway"), 10: row("router", "gateway") };
  assert.equal(kept((t) => torn[t] ?? row(), ids), "2,3,4,5,6,7,8");
  assert.equal(kept(() => row(), ids), times.join());
  assert.equal(kept((t) => row(...(t === 5 ? ["router"] : [])), ids), times.join());
  assert.equal(kept((t) => row(...(t > 2 ? ["gateway"] : [])), ids, 3), "1,2,3,4,5,6,7", "a target that stopped long ago does not empty the chart");
  assert.equal(kept((t) => torn[t] ?? row(), []), times.join(), "without path targets");
});
