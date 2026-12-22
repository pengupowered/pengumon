// The times that repeat: loss that keeps coming back at the same time of day (GET /api/repeats, docs/api.md), as a note above
// the list. loadRepeats reads them (at the start, when incidents_version moves, on a Save or another zone); "Hide this" and
// "Show" are kept by the server for this install. present() makes the note's part of the card's view model.

import { localFormat, zoneParams } from '../../js/clock.js';
import { detailText, getJson, request } from '../../js/api.js';

const MIN_GAP = 30000; // (incidents_version moves every few seconds on a line that flaps; the report routes are rate limited)
let found = [];
let seq = 0;
let last = 0;
let timer = null;
let sink = () => {};

export function bindRepeats(onChange) { sink = onChange; }
export const repeatData = () => found;

// Reads them; a failure keeps what is shown. `now`: at once (another zone), else at most once in MIN_GAP, the last call kept.
export async function loadRepeats(now = false) {
  clearTimeout(timer);
  const wait = now ? 0 : last + MIN_GAP - Date.now();
  if (last && wait > 0) { timer = setTimeout(loadRepeats, wait, true); return; }
  last = Date.now();
  const mine = ++seq;
  try {
    const body = await getJson(`/api/repeats?${zoneParams()}`);
    if (mine === seq) { found = body.repeats || []; sink(); }
  } catch (err) {
    if (mine === seq) console.warn(`The repeating times could not be read: ${err.message}`);
  }
}

// Hides or shows these findings (by id); throws when the server refuses.
export async function hideRepeats(ids, hidden) {
  for (const id of ids) {
    const res = await request(`/api/repeats/${encodeURIComponent(id)}/hidden`, { method: hidden ? 'PUT' : 'DELETE' });
    if (!res.ok) throw new Error(detailText(res.detail, `HTTP ${res.status}`));
    seq += 1; // (an answer on its way was made before this)
    found = found.map((r) => (r.id === id ? { ...r, hidden } : r));
  }
  sink();
}

// ---------- the view model ----------

const dayOf = (ms) => localFormat(ms, { year: 'numeric', month: 'short', day: 'numeric' });
function lastSeen(sec, nowMs) {
  const day = dayOf(sec * 1000);
  if (day === dayOf(nowMs)) return 'last today';
  if (day === dayOf(nowMs - 86400000)) return 'last yesterday';
  return `last ${localFormat(sec * 1000, { month: 'short', day: 'numeric' })}`;
}

export const nameOf = (r) => `${r.time}, ${r.rhythm}`;

// The note: { items: [{id, lead, text, sub, show, hide}], hidden: {text, show} or null }; null when there is nothing to say.
export function present(repeats, nowMs) {
  const list = repeats || [];
  const away = list.filter((r) => r.hidden).length;
  if (!list.length) return null;
  return {
    items: list.filter((r) => !r.hidden).map((r) => {
      const n = r.incident_ids.length;
      const brief = r.brief_losses ? `${r.brief_losses} too brief for the list` : null;
      return {
        id: r.id, lead: `${nameOf(r)}:`, text: r.text,
        sub: [r.seen_text, lastSeen(r.last_at, nowMs), brief].filter(Boolean).join(' · '),
        show: n ? { action: 'showRepeat', arg: r.id, label: n === 1 ? 'Show it' : `Show the ${n}` } : null,
        hide: { action: 'hideRepeat', arg: r.id, label: 'Hide this' }
      };
    }),
    hidden: away ? { text: `${away} repeating ${away === 1 ? 'time' : 'times'} hidden.`, show: { action: 'unhideRepeats', label: 'Show' } } : null
  };
}

// Incident id to the sentence of the shown finding it belongs to (the rows' "repeats" tag).
export function repeatOf(repeats) {
  const of = new Map();
  (repeats || []).filter((r) => !r.hidden).forEach((r) => r.incident_ids.forEach((id) => of.set(id, `${nameOf(r)}: ${r.text}`)));
  return of;
}
