// When it breaks, the model: packet loss by day and hour over the last 7 days, 168 hours back to the end of the hour in
// progress (GET /api/report/loss-grid), all targets together, on the sequential loss scale, with one sentence naming the
// hours where most loss falls. Rows are dates, so the oldest holds only the hours from the window's start and the newest
// the hours up to now: the hours of those rows outside the window are drawn blank (`outside`), not as "no data". Every hour that has
// begun is a button that lists the incidents of that hour in the Incidents panel (showIncidentWindow, panels/incidents),
// which says so when there are none; an hour still to come is only a cell. The hours are the server's, on the clock of
// the zone it used (Settings, else this browser's): when each one begins comes with the answer (day_starts, and
// hour_starts on a day the clocks change), so a click lists the right stretch whatever this browser's zone. Refreshed
// every 15 minutes. present() makes the view model every view draws (view.js is the standard one; docs/themes.md,
// "Drawing a card").

import { createCard } from '../../js/cards.js';
import { registerActions } from '../../js/dispatch.js';
import { zoneParams } from '../../js/clock.js';
import { fillRangeSelect, onRetentionChange, rangeOptions, retentionDays } from '../../js/ranges.js';
import standard from './view.js';
import { everyWhileVisible } from '../../js/timers.js';
import { getJson } from '../../js/api.js';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const hh = (h) => `${String(h % 24).padStart(2, '0')}:00`;
// When hour h (0..24) of day d begins, from the answer: an hour of a day the clocks change is listed, any other is
// that day's start plus h hours.
const hourStart = (grid, d, h) => grid.hour_starts[d]?.[h] ?? grid.day_starts[d] + h * 3600;

let card = null;
let rangeId = '7d'; // the window (the control in the card's header: js/ranges.js); '90d' and 'all' answer the weekday fold
const options = () => rangeOptions({ days: retentionDays('probes'), min: '7d' });
// the days of the window asked of the server (All: what the probes are kept for)
const windowDays = () => Math.round((options().find((o) => o.id === rangeId) || { seconds: 7 * 86400 }).seconds / 86400);
const FOLD_FROM_DAYS = 31; // a window past this is folded by the server: a row per weekday (reports/loss_grid.py)

// loss % -> the sequential scale step (0..4, tokens --q0..--q4); null: no probes
export function step(pct) {
  if (pct === null || pct === undefined) return null;
  return pct <= 0 ? 0 : pct < 0.5 ? 1 : pct < 2 ? 2 : pct < 5 ? 3 : 4;
}

// The 4-hour window with the most lost probes, and on how many days it had a real share of them: the sentence as text and
// as parts (a part with `strong` is set in bold). It may be quoted to the provider, so it leaves out the loss that
// started at the home's own router or gateway (lost_past_home), a day counts only with REAL_SHARE of an even day's part and
// REAL_PROBES lost probes, and the advice to name it comes only for enough such days and a clear part of the loss.
const REAL_SHARE = 0.5;
const REAL_PROBES = 5;
const NAME_DAYS = 3;
const NAME_SHARE = 0.3; // (4 of 24 hours are 0.17 by chance)
// (a folded answer's `days` is the count asked; a per-date grid's is the list of its dates)
const spanDays = (grid) => (typeof grid.days === 'number' ? grid.days : grid.start !== undefined && grid.end !== undefined ? Math.round((grid.end - grid.start) / 86400) : grid.days.length);
const folded = (grid) => grid.fold === 'weekday';

function insight(grid) {
  const say = (parts) => ({ text: parts.map((p) => p.text).join(''), parts });
  const sum = (rows) => rows.reduce((a, row) => a + row.reduce((b, v) => b + (v || 0), 0), 0);
  const all = sum(grid.lost);
  if (!all) return say([{ text: `No packet loss in the last ${spanDays(grid)} days.` }]);
  const lost = grid.lost_past_home || grid.lost;
  const total = sum(lost);
  if (total < REAL_PROBES && total < all) return say([{ text: `The packet loss of the last ${spanDays(grid)} days began at your own router or gateway, not at the provider.` }]);
  const lostByHour = Array.from({ length: 24 }, (_, h) => lost.reduce((a, row) => a + (row[h] || 0), 0));
  let best = 0;
  let bestSum = -1;
  for (let h = 0; h < 24; h++) {
    const here = [0, 1, 2, 3].reduce((a, k) => a + lostByHour[(h + k) % 24], 0);
    if (here > bestSum) { bestSum = here; best = h; }
  }
  const real = Math.max(REAL_PROBES, (REAL_SHARE * bestSum) / lost.length);
  const perDay = lost.map((row) => [0, 1, 2, 3].reduce((a, k) => a + (row[(best + k) % 24] || 0), 0));
  const days = perDay.filter((n) => n >= real).length;
  const single = Math.max(...perDay) > bestSum / 2; // (one bad day is no pattern)
  const share = bestSum / total;
  const what = total < all ? ' of the loss past your own router and gateway falls between ' : ' of the lost probes fall between ';
  // (folded: all the weekdays added up, so the weekdays that have it)
  const on = folded(grid) ? `on ${days} of 7 weekdays (by weekday and hour, last ${spanDays(grid)} days)` : `on ${days} ${days === 1 ? 'day' : 'days'} in the last ${spanDays(grid)} days`;
  const advice = !days ? '' : days < NAME_DAYS || single ? ` ${single && days > 1 ? `Most of it came on one ${folded(grid) ? 'weekday' : 'day'}: no pattern.` : 'Too few days to call it a pattern.'}` : share >= NAME_SHARE ? ' Worth naming when you call the provider.' : '';
  return say([{ text: `${Math.round(share * 100)}%`, strong: true }, { text: what }, { text: `${hh(best)} and ${hh(best + 4)}`, strong: true },
    { text: `${days ? `, ${on}` : ', only a few on any day'}.${advice}` }]);
}

// One hour as the views draw it: { id, outside (not in the window: blank), future, q (0..4, null: no probes), label, tip, aria, start, end, lost, sent }.
function cell(grid, d, h, name, now) {
  const pct = grid.loss_pct[d][h];
  const q = step(pct);
  const what = q === null ? 'no probes' : pct > 0 ? `loss ${pct.toFixed(2)}% (${grid.lost[d][h]} of ${grid.sent[d][h]})` : 'no loss';
  const label = `${name} ${hh(h)}–${hh(h + 1)}`;
  const id = `${d}-${h}`;
  // a folded grid adds up the same hour of every such weekday in the window: no single hour to open in the Incidents panel
  if (folded(grid)) return { id, folded: true, q, label, tip: `${label} · ${what}, every ${name} of the last ${spanDays(grid)} days added up`, aria: `${label}, ${what}, every ${name} of the last ${spanDays(grid)} days added up` };
  const start = hourStart(grid, d, h);
  const end = hourStart(grid, d, h + 1);
  if (grid.outside && grid.outside[d][h]) return { id, outside: true, q: null, label, tip: '', aria: `${label}, outside the last ${spanDays(grid)} days` };
  if (start > now) return { id, future: true, q, label, tip: `${label} · not yet`, aria: `${label}, not yet` };
  // the hour the clocks go back happens twice, the one they skip not at all
  const clocks = end - start > 3600 ? ' (twice: the clocks went back)' : end <= start ? ' (none: the clocks went forward)' : '';
  return { id, future: false, q, label, start, end, lost: grid.lost[d][h] || 0, sent: grid.sent[d][h] || 0,
    tip: `${label + clocks} · ${what} · click for its incidents`, aria: `${label}${clocks}, ${what}: show the incidents` };
}

// The view model for an answer of the server: { state: 'ready', label, legend: {low, high}, hours: ['', '', ..], rows:
// [{id, name, cells}], hint, insight: {text, parts} }.
export function present(grid, now) {
  const insightNow = insight(grid);
  return {
    state: 'ready',
    label: `Packet loss by ${folded(grid) ? 'weekday' : 'day'} and hour, last ${spanDays(grid)} days. ${insightNow.text}`,
    legend: { low: '0%', high: '≥ 5%' },
    hours: Array.from({ length: 24 }, (_, h) => (h % 6 === 0 ? String(h).padStart(2, '0') : '')),
    rows: grid.loss_pct.map((row, d) => {
      // (30 rows: a weekday alone is ambiguous, so it comes with the day of the month)
      const name = folded(grid) ? DAYS[grid.weekdays ? grid.weekdays[d] : d]
        : spanDays(grid) > 7 ? `${DAYS[grid.weekdays[d]]} ${Number(grid.days[d].slice(8))}` : DAYS[grid.weekdays[d]] || grid.days[d];
      return { id: String(d), name, cells: row.map((_, h) => cell(grid, d, h, name, now)) };
    }),
    hint: { text: 'Click an hour for its incidents', shown: !folded(grid) && grid.loss_pct.some((row, d) => row.some((_, h) => !(grid.outside && grid.outside[d][h]) && hourStart(grid, d, h) <= now)) },
    folded: folded(grid),
    insight: insightNow
  };
}

// Made-up grid for the parity test of the card's views: two days, one hour with loss, one with none, the rest of the second
// day still to come.
export function fixture() {
  const start = 1767225600; // a fixed moment, a day's start
  const rows = (v) => Array.from({ length: 2 }, () => Array(24).fill(v));
  const lost = rows(0);
  const sent = rows(60);
  const pct = rows(0);
  lost[0][3] = 4; pct[0][3] = (4 / 60) * 100;
  pct[1][1] = null; sent[1][1] = 0;
  const grid = { days: ['2026-01-01', '2026-01-02'], weekdays: [3, 4], day_starts: [start, start + 86400, start + 172800], hour_starts: [null, null], sent, lost, loss_pct: pct };
  return present(grid, start + 86400 + 6 * 3600 + 30);
}

// Draws an answer.
let shownGrid = null;
let shownRange = ''; // the range that answer is of
let failure = ''; // why the last refresh failed, while the card goes on showing an older answer
function renderHeat(grid) {
  shownGrid = grid;
  if (card) card.update(present(grid, Date.now() / 1000));
}

async function load() {
  const range = rangeId;
  try {
    const grid = await getJson(`/api/report/loss-grid?days=${windowDays()}&${zoneParams()}`);
    failure = '';
    shownRange = range;
    renderHeat(grid);
    markMeta();
  } catch (e) {
    if (shownGrid && shownRange === rangeId) { // a failed refresh keeps what is loaded
      failure = `Could not refresh the loss grid: ${e.message}`;
      markMeta();
      return;
    }
    shownGrid = null;
    failure = '';
    markMeta();
    if (card) card.update({ state: 'error', error: `Could not load the loss grid: ${e.message}` });
  }
}

// The words in the header; while a refresh has failed they say that what is shown is out of date (the reason on hover).
function markMeta() {
  const meta = document.getElementById('heatMeta');
  if (!meta) return;
  const words = windowDays() >= FOLD_FROM_DAYS ? `by weekday and hour, ${windowDays()} days` : `loss by hour, ${windowDays()} days`;
  meta.textContent = `${words}${failure ? ' · out of date' : ''}`;
  meta.title = failure;
}

// The range control and the words in the header.
function markDays() {
  const host = document.getElementById('heatRanges');
  const list = options();
  if (!list.some((o) => o.id === rangeId)) rangeId = '7d'; // (a retention that no longer keeps the range)
  if (host) fillRangeSelect(host, { options: list, value: rangeId, action: 'setHeatDays', label: 'When it breaks window' });
  markMeta();
}

registerActions('change', {
  setHeatDays: (el) => {
    if (el.value === rangeId || !options().some((o) => o.id === el.value)) return;
    rangeId = el.value;
    shownGrid = null; // (the old window's answer is not drawn again while the new one loads)
    failure = '';
    markDays();
    load();
  }
});

export function initHeat(section) {
  card = createCard({ panel: 'heat', root: section.querySelector('.panel-b'), standard, fixture });
  markDays();
  onRetentionChange(() => { markDays(); load(); });
  load();
  everyWhileVisible(load, 900000);
  everyWhileVisible(() => { if (shownGrid) renderHeat(shownGrid); }, 60000); // an hour that has begun becomes a button
  document.addEventListener('zonechange', load);
}
