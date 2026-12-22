// Path health, "the last 24 hours": one sentence under the verdict, so a page that is green now still says what happened
// this morning. From GET /api/outages (the drops that belong together; a minor incident, a brief loss and an expected
// busy-line spell are in none) and GET /api/uptime, which says how much of the time was not watched at all. An outage is
// one with a critical drop; one without is a degraded spell, and said as such. Read when the incidents change and every
// minute as the window rolls. No sentence while it is not known: never "no outages" from a failed or empty answer.

import { getJson } from '../../js/api.js';
import { localFormat, zoneParams } from '../../js/clock.js';
import { everyWhileVisible } from '../../js/timers.js';

const DAY = 86400;
// The cause words of the app (js/roles.js CAUSES), as they read in a sentence.
const WHERE = { router: 'your home network (router)', gateway: 'the gateway (modem)', line: 'the line or provider', isp: 'the provider\'s network',
  internet: 'the internet servers', dns: 'DNS' };

function where(outages) {
  let places = [...new Set(outages.flatMap((o) => o.places))];
  if (places.includes('line')) places = places.filter((p) => p !== 'isp'); // "line or provider" holds both
  const words = places.map((p) => WHERE[p]).filter(Boolean);
  return words.length && words.length <= 2 ? `, on ${words.join(' and ')}` : '';
}

const spanText = (s) => (s < 60 ? `${Math.max(1, Math.round(s))} s` : s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`);

function timeText(ts, now) {
  const time = localFormat(ts * 1000, { hour: '2-digit', minute: '2-digit' });
  const day = (at) => localFormat(at * 1000, { year: 'numeric', month: 'numeric', day: 'numeric' });
  return day(ts) === day(now) ? `at ${time}` : `yesterday at ${time}`;
}

// Seconds of the last 24 hours in which nothing was probed (uptime blocks where no target has data; the block that is
// still filling left out), or null when that is all of it.
export function unwatched(uptime) {
  const { targets, bounds } = uptime || {};
  if (!targets || !targets.length || !bounds) return null;
  let seconds = 0;
  let watched = 0;
  for (let i = 0; i < bounds.length - 2; i++) {
    if (targets.every((t) => t.cells[i] === 'no_data')) seconds += bounds[i + 1] - bounds[i];
    else watched += 1;
  }
  return watched ? seconds : null;
}

// The view model: { level: good | warn | crit, text, link: { label, start, end, window } | null }, or null.
// `outages`: GET /api/outages' list (null: not known); `missing`: unwatched() of the same time; `now` in epoch seconds.
export function presentDay(outages, missing, now) {
  if (!Array.isArray(outages) || missing === null || missing === undefined) return null;
  const down = outages.filter((o) => o.severity === 'critical');
  const found = down.length ? down : outages;
  const gap = missing >= 3600 ? ` Not watched for ${Math.floor(missing / 3600)} h of that time.` : '';
  if (!found.length) return { level: 'good', text: `No outages in the last 24 hours.${gap}`, link: null };

  const noun = down.length ? 'outage' : 'degraded spell';
  const count = `${found.length} ${noun}${found.length === 1 ? '' : 's'}`;
  const total = spanText(found.reduce((a, o) => a + (down.length ? o.down_seconds : o.affected_seconds), 0));
  const open = found.filter((o) => o.ongoing).sort((a, b) => b.start_time - a.start_time)[0];
  const since = open ? `going on since ${timeText(open.start_time, now).replace(/^at /, '')} (${spanText(now - open.start_time)})` : '';
  const head = `Last 24 h: ${down.length ? '' : 'no outages, but '}`;
  let text;
  if (found.length === 1) text = `${head}${count}, ${open ? since : `${total}, ${timeText(found[0].start_time, now)}`}${where(found)}.`;
  else text = `${head}${count}, ${total}${where(found)}.${open ? ` One is ${since.replace('going on', 'going on now,')}.` : ''}`;

  const single = found.length === 1 ? found[0] : null;
  return {
    level: down.length && open ? 'crit' : 'warn',
    text: text + gap,
    link: {
      label: single ? 'See it' : 'See them',
      start: Math.floor(single ? single.start_time - 1 : now - DAY), end: Math.ceil(single && single.end_time !== null ? single.end_time + 1 : now),
      window: single ? `${down.length ? 'Outage' : 'Degraded spell'} ${timeText(single.start_time, now)}` : 'Last 24 hours'
    }
  };
}

// Reads the line's data and hands `push` the view model (null on any failure), now, every minute and on each change of
// the incidents (the `incidents_version` topic).
export function watchDay(bus, push, { hidden = () => false } = {}) {
  let seq = 0;
  let last = 'null';
  const read = async () => {
    const mine = ++seq;
    let vm = null;
    try {
      const [outages, uptime] = await Promise.all([getJson('/api/outages?hours=24&limit=5000'), getJson(`/api/uptime?window=24h&${zoneParams()}`)]);
      vm = presentDay(outages.outages, unwatched(uptime), Date.now() / 1000);
    } catch { vm = null; }
    if (mine !== seq) return;
    if (vm && vm.link && hidden()) vm.link = null;
    const key = JSON.stringify(vm);
    if (key === last) return;
    last = key;
    push(vm);
  };
  let version;
  bus.subscribe('incidents_version', (v) => {
    if (v === version) return;
    const first = version === undefined; // the version the page starts with: the read below has it
    version = v;
    if (!first) read();
  });
  document.addEventListener('zonechange', read);
  everyWhileVisible(read, 60000);
  return read();
}
