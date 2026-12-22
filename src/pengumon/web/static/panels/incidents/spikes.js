// The brief events of the timeline's range that are counted, not listed: latency spikes (GET /api/latency-spikes: slow or
// jittery probes with no loss) and brief losses (GET /api/brief-losses: loss over within seconds), docs/api.md. loadSpikes
// reads both, and model.js calls it when the range changes, the incidents_version moves (a new one bumps it), a Save changes
// the rules or the zone moves. An answer for another range than the card shows now is not used: the block waits for its own.

import { zoneParams } from '../../js/clock.js';
import { stripBars, stripStyle } from '../../js/spike-strip.js';
import { getJson } from '../../js/api.js';

const feeds = {
  spikes: { url: '/api/latency-spikes', name: 'Latency spikes', data: null, seq: 0 }, // data: { hours, body }
  brief: { url: '/api/brief-losses', name: 'Brief losses', data: null, seq: 0 }
};
let sink = () => {};

// Where an answer goes: called after every answer that is still wanted.
export function bindSpikes(onChange) { sink = onChange; }

// The last answer, when it is for a window of `hours`; else null.
const dataOf = (feed, hours) => (feed.data && feed.data.hours === hours ? feed.data.body : null);
export const spikeData = (hours) => dataOf(feeds.spikes, hours);
export const briefData = (hours) => dataOf(feeds.brief, hours);

// Reads the last `hours` hours; a failure keeps what is shown (the block is an extra: the card works without it). A new
// window (a range) is read at once; the same window again (incidents_version moves every few seconds on a line that flaps) at
// most once in MIN_GAP, the last call kept: the report routes are rate limited (60 answers a minute for all of them).
const MIN_GAP = 30000;
let last = { hours: null, at: 0 };
let timer = null;
export function loadSpikes(hours) {
  clearTimeout(timer);
  timer = null;
  const wait = last.hours === hours ? last.at + MIN_GAP - Date.now() : 0;
  if (wait > 0) { timer = setTimeout(() => { timer = null; loadSpikes(hours); }, wait); return Promise.resolve(); }
  last = { hours, at: Date.now() };
  return Promise.all(Object.values(feeds).map((feed) => read(feed, hours)));
}

async function read(feed, hours) {
  const mine = ++feed.seq;
  try {
    const body = await getJson(`${feed.url}?hours=${hours}&${zoneParams()}`);
    if (mine === feed.seq) { feed.data = { hours, body }; sink(); }
  } catch (err) {
    if (mine === feed.seq) console.warn(`${feed.name} could not be read: ${err.message}`);
  }
}

// ---------- the view model ----------

// Where the spikes were, as a phrase for "mostly ...": the server's stages (reports/spikes.py STAGE_WORDS).
const STAGE_PHRASE = {
  router: 'at the home router', gateway: 'at the gateway', line: 'on the line', isp: 'at the ISP hops',
  internet: 'at the internet servers', dns: 'at DNS lookups', load: 'while the line was busy', unknown: 'at an unknown place'
};

// "2 min", "90 s": the wait as the setting is in force.
function afterWords(seconds) {
  const s = Number(seconds);
  return s >= 60 && s % 60 === 0 ? `${s / 60} min` : `${Number(s.toFixed(1))} s`; // (as the server words it: reports/spikes.py after_words)
}

const dayText = (d) => {
  const at = new Date(`${d}T12:00:00Z`);
  const part = (o) => at.toLocaleDateString('en-US', { ...o, timeZone: 'UTC' });
  return `${part({ weekday: 'short' })} ${part({ month: 'short', day: 'numeric' })}`;
};
// One line of the Incidents card's block from an answer of either route: { quiet: true, title, summary } for a range
// without any, else { title, summary, where, style, bars, aria, quiet }.
function line(body, { title, none, one, many, extra = () => null }) {
  if (!(body.count > 0)) return { quiet: true, title, summary: none, where: '', style: '', bars: [], aria: '' };
  const span = Math.max(1, Math.round((body.window_end - body.window_start) / 86400));
  const today = body.days.length ? body.days[body.days.length - 1].count : 0;
  const top = body.by_stage[0];
  const share = top ? top.count / body.count : 0;
  const lead = share >= 1 ? 'all' : share > 0.5 ? 'mostly' : 'most often';
  const cells = body.days.map((d) => ({ id: d.day, name: dayText(d.day), count: d.count, hours: d.hours, cut: !!d.partial, more: extra(d) }));
  const summary = `${body.count} in ${span} days · ${today} today`;
  return {
    quiet: false, title, summary,
    where: [top ? `${lead} ${STAGE_PHRASE[top.stage] || top.stage}` : '', extra(body)].filter(Boolean).join(' · '),
    style: stripStyle(cells), bars: stripBars(cells, 'day', [one, many]),
    aria: `${title} ${summary}`
  };
}

// The latency spikes' line: null when there is nothing to say (no answer yet, or the rule "a latency incident at once" is
// set: nothing is a spike then).
export function present(body) {
  if (!body || !(body.incident_after_seconds > 0)) return null;
  return line(body, { title: `Latency spikes (no loss, < ${afterWords(body.incident_after_seconds)}):`,
    none: 'No latency spikes in this range', one: 'spike', many: 'spikes' });
}

// How many came during the home's own heavy traffic (a count of the range, or of one day).
const busy = (x) => (x.during_burst > 0 ? `${x.during_burst} while your traffic was high` : null);

// The brief losses' line: null with no answer, and with the rule off (a loss incident at once) unless the range still holds
// some from before.
export function presentBrief(body) {
  if (!body || (!(body.incident_after_seconds > 0) && !(body.count > 0))) return null;
  const after = body.incident_after_seconds > 0 ? ` (< ${afterWords(body.incident_after_seconds)})` : '';
  return line(body, { title: `Brief losses${after}:`, none: 'No brief losses in this range', one: 'brief loss', many: 'brief losses', extra: busy });
}
