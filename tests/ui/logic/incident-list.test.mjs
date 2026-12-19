// What the incident list asks the server for (panels/incidents/list.js): one request per range, only for what is older than
// it holds, whole outages, never a gap or a duplicate. A stand-in server that answers ranges as the real one does.
import { dashboard, serve } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";

const DAY = 86400;
let lists = 0;
// A list of its own (the module keeps one per page) and a server with `count` incidents, one every `every` seconds, newest first.
const start = async (count, every, outages = []) => {
  const now = Date.now() / 1000;
  const all = Array.from({ length: count }, (_, i) => ({ id: count - i, start_time: now - 600 - i * every, end_time: now - 560 - i * every }));
  all.slice(0, -1).forEach((i) => { if (i.start_time < now - 7 * DAY && i.start_time > now - 7 * DAY - 3600) i.end_time = now - 7 * DAY + 60; }); // one that runs across the week's edge is in both answers
  const asked = [];
  serve((path, _options, query) => {
    if (path === "/api/incidents/count") return { body: { total: all.length, expected: 0 } };
    if (path === "/api/outages") { asked.push("outages"); return { body: { outages: outages.map((rows) => ({ drops: rows.length, incident_ids: rows.map((i) => all[i].id) })) } }; }
    const [since, limit, offset] = ["since", "limit", "offset"].map((k) => Number(query.get(k) ?? 0));
    const until = Number(query.get("until") ?? Infinity);
    asked.push(`${since ? `${Math.round((now - since) / DAY)} d` : "newest"}${until < Infinity ? ` before ${Math.round((now - until) / DAY)} d` : ""} ${limit}@${offset}`);
    return { body: all.filter((i) => i.end_time >= since && i.start_time <= until).slice(offset, offset + limit) };
  });
  const list = await dashboard(`panels/incidents/list.js?${++lists}`);
  let held = [];
  list.bindIncidents((rows) => { held = rows; });
  const back = (days) => now - days * DAY;
  return { list, back, requests: () => asked.splice(0).filter((a) => a !== "outages"), ids: () => held.map((i) => i.id), newest: (n) => all.slice(0, n).map((i) => i.id) };
};

test("a longer range asks once, for what is older than the list holds, and joins it without a gap or a duplicate", async () => {
  const { list, back, requests, ids, newest } = await start(700, 6 * 3600); // 175 days
  await list.reload(back(7));
  assert.deepEqual([requests(), ids()], [["7 d 5000@0"], newest(29)]);
  await list.loadSince(back(90));
  assert.deepEqual([requests(), ids()], [["90 d before 7 d 5000@0"], newest(360)]);
  await list.loadSince(back(30));
  assert.deepEqual(requests(), [], "it reaches that far already");
  await list.loadSince(back(180));
  assert.deepEqual([requests(), ids(), list.hasMore()], [["180 d before 90 d 5000@0"], newest(700), false]);
});

test("reloads asked for together are one read of everything loaded so far", async () => {
  const { list, back, requests, ids, newest } = await start(700, 6 * 3600);
  await list.reload(back(7));
  await list.loadSince(back(90));
  requests();
  await Promise.all([1, 2, 3, 4, 5].map(() => list.reload()));
  assert.deepEqual([requests(), ids()], [["90 d 5000@0"], newest(360)]);
});

test("more than the range: pages of 50 from where the list ends, then everything", async () => {
  const { list, back, requests, ids, newest } = await start(300, 2 * 3600); // 84 in a week, and the one across its edge
  await list.reload(back(7));
  await list.loadMore();
  assert.deepEqual([requests(), ids()], [["7 d 5000@0", "newest 50@85"], newest(135)]);
  await list.loadAll();
  assert.deepEqual([requests(), ids(), list.hasMore()], [["newest 4865@135"], newest(300), false]);
});

test("an outage is never cut: older incidents are loaded until its drops are all there", async () => {
  const { list, back, requests, ids, newest } = await start(120, 3 * DAY, [[51, 52, 53]]); // the week holds 3
  await list.reload(back(7));
  assert.deepEqual([requests(), ids()], [["7 d 5000@0", "newest 50@3", "newest 50@53"], newest(103)]);
});

test("the list stops at its cap, also when the server has more", async () => {
  const { list, back, ids } = await start(6500, 600);
  await list.reload(back(180));
  await list.loadAll();
  assert.deepEqual([ids().length, list.CAP, list.hasMore(), list.totalCounts().total], [5000, 5000, false, 6500]);
});
