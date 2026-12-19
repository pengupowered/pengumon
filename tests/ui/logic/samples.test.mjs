// Every card's sample data (fixture(), drawn by the card tests) uses only grades the server sends, so a card is not tested with
// data it can never get. PENGUMON_GRADES: the server's words, from tests/test_ui_logic.py.
import { dashboard } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";
import { EXTREMES } from "../cards/extremes.mjs";

const GRADES = (process.env.PENGUMON_GRADES ?? "good,warn,critical").split(",");
const { default: docsis } = await dashboard("panels/line/docsis.js");

function gradesIn(value, found = []) {
  if (value && typeof value === "object") {
    if (value.grades) found.push(...Object.values(value.grades));
    Object.values(value).forEach((v) => gradesIn(v, found));
  }
  return found;
}

test("the line card's readings", async () => {
  const snaps = [docsis.sample.snap];
  const load = async (path) => (path === "panels/line/docsis.js" ? { default: { ...docsis, reader: () => (snap) => { snaps.push(snap); return {}; } } } : dashboard(path));
  for (const make of Object.values(EXTREMES.line)) await make(load);
  assert.equal(snaps.length, 1 + Object.keys(EXTREMES.line).length);
  const grades = gradesIn(snaps);
  assert.ok(grades.length > 8);
  assert.deepEqual(grades.filter((g) => !GRADES.includes(g)), []);
});
