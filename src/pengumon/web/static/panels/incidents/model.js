// Incidents card, the model: the list the panel works from (list.js), search, paging, the busy-line toggle, the time window
// another panel picked, and the view model every view of the card draws (view.js is the standard one; docs/themes.md,
// "Drawing a card"). The body is the 7-day timeline, the window bar and the list of incidents (one line each: what, status,
// when, how long, where; the description, load and evidence are the inspector's, which a row opens: the inspector is a
// dialog, not a card). Drops that belong together (an outage of 2 or more, GET /api/outages) are one row that opens to its
// drops, which are the incident rows as they always were; an outage is shown whole (all its drops loaded) or not yet. The header (count, busy-line toggle, filter, page size) and the footer (pager) are the frame, kept
// here.

import { registerActions } from '../../js/dispatch.js';
import { createCard } from '../../js/cards.js';
import { icon, STATUS } from '../../js/dom.js';
import { localFormat, nextMidnight, zoneOffsetMs } from '../../js/clock.js';
import { numText } from '../../js/escape.js';
import { CAUSES, CAUSE_SHORT } from '../../js/roles.js';
import { CAP, hasMore, isLoading, loadAll, loadMore, loadSince, loadedOutages, oldestLoaded, totalCounts } from './list.js';
import { causeOf, durationOf, incidentDuration, levelOfIncident, statusWord, titleOf, whenText } from './incidents.js';
import { settingsValues, val } from '../../js/settings-values.js';
import { bindSpikes, briefData, loadSpikes, present as presentSpikes, presentBrief, spikeData } from './spikes.js';
import { bindRepeats, hideRepeats, loadRepeats, nameOf, present as presentRepeats, repeatData, repeatOf } from './repeats.js';
import { toast } from '../../js/chrome.js';
import standard from './view.js';
import { everyWhileVisible } from '../../js/timers.js';
import { fillRangeSelect, onRetentionChange, rangeOptions, retentionDays } from '../../js/ranges.js';

const DAY = 86400;

let card = null;
let root = null;
let allRawIncidents = [];
let incidentSearchQuery = '';
let incidentPageSize = 10;
let incidentCurrentPage = 1;
let showExpectedIncidents = false;
const openOutages = new Set(); // outage ids whose drops are listed (state that survives a theme switch)
let timelineRange = '7d'; // the timeline's window (the range control in the card's header: js/ranges.js)
const options = () => rangeOptions({ days: retentionDays('incidents'), min: '7d' });
let incidentWindow = null; // {start, end, label, lost, sent}: only the incidents overlapping this time (showIncidentWindow);
// with `ids` (a Set): only these incidents, the ones of a time that repeats (showRepeat)

const overlaps = (inc, win) => (win.ids ? win.ids.has(inc.id) : inc.start_time < win.end && (inc.end_time ?? Date.now() / 1000) > win.start);

// ---------- the view model ----------

// The last 7 x 24 hours as one lane per cause, each incident a bar where and as long as it happened (busy-line ones hatched,
// an ongoing one ringed); a bar opens the inspector. The window ends now (no empty future); its day labels sit at the local
// midnights inside it (and at its start, left for the view to drop when the lane has no room for it), not in 7 equal columns. `visible`: the
// incidents the toggle shows. Positions are percents of the lane (bars) or fractions of the window (now, the window, the
// days).
const MIN_LAST_DAY = 0.06; // the newest day is labeled at its midnight only when that leaves room for the label before now

function dayMarks(start, end) {
  const span = end - start;
  const cuts = [];
  for (let m = nextMidnight(start * 1000) / 1000; m < end; m = nextMidnight(m * 1000) / 1000) cuts.push(m);
  const day = (at) => localFormat((at + 3600) * 1000, { weekday: 'short' }); // an hour in: the day that begins at `at`
  if (span > 14 * DAY) {
    // weeks: a label only at the Mondays ("Nov 3"), one per week; a hairline per midnight to 30 days, then one per week
    const monday = (m) => new Date((m + 3600) * 1000 + zoneOffsetMs((m + 3600) * 1000)).getUTCDay() === 1;
    const mondays = cuts.filter(monday);
    const lines = (span > 30 * DAY ? mondays : cuts).map((m) => (m - start) / span);
    if (span > 60 * DAY) {
      // months: a label at each first of the month ("Nov", and "Jan 2027" at a new year), the first cut month's name at the
      // start (the view drops it when the next label is too close)
      const first = (m) => new Date((m + 3600) * 1000 + zoneOffsetMs((m + 3600) * 1000)).getUTCDate() === 1;
      const month = (m) => localFormat((m + 3600) * 1000, { month: 'short' });
      const yearly = (m) => localFormat((m + 3600) * 1000, { month: 'short', year: 'numeric' });
      const marks = cuts.filter((m) => first(m) && 1 - (m - start) / span >= MIN_LAST_DAY)
        .map((m) => ({ at: (m - start) / span, label: new Date((m + 3600) * 1000 + zoneOffsetMs((m + 3600) * 1000)).getUTCMonth() === 0 ? yearly(m) : month(m) }));
      marks.unshift({ at: 0, label: month(start) });
      return { marks, cuts: lines };
    }
    const weekly = mondays.filter((m) => 1 - (m - start) / span >= MIN_LAST_DAY)
      .map((m) => ({ at: (m - start) / span, label: localFormat((m + 3600) * 1000, { month: 'short', day: 'numeric' }) }));
    return { marks: weekly, cuts: lines };
  }
  // a midnight just before now keeps its hairline but no label: the label would run past the end of the lane
  const marks = cuts.filter((m) => 1 - (m - start) / span >= MIN_LAST_DAY).map((m) => ({ at: (m - start) / span, label: day(m) }));
  marks.unshift({ at: 0, label: localFormat(start * 1000, { weekday: 'short' }) });
  return { marks, cuts: cuts.map((m) => (m - start) / span) };
}

function timeline(visible, win, nowMs, days = 7) {
  const now = nowMs / 1000;
  const end = now; // the window ends now
  const start = end - days * DAY;
  const list = visible.filter((i) => (i.end_time ?? now) >= start);
  if (!list.length) return null;
  const span = end - start;
  const marks = dayMarks(start, end);
  const shownWin = win && !win.ids && win.end > start ? win : null;
  return {
    lanes: CAUSES.filter(([key]) => list.some((i) => (i.cause || 'unknown') === key)).map(([key, word]) => ({
      key, word,
      bars: list.filter((i) => (i.cause || 'unknown') === key).map((i) => {
        const active = i.duration_seconds === null || i.duration_seconds === undefined;
        const label = `${titleOf(i)} · ${whenText(i.start_time)} · ${active ? 'ongoing' : durationOf(i).long}${i.expected ? ' · expected' : ''}`;
        return { id: i.id, level: levelOfIncident(i), expected: !!i.expected, ongoing: active,
          left: ((Math.max(start, i.start_time) - start) / span) * 100, width: Math.max(0.45, (((i.end_time ?? now) - Math.max(start, i.start_time)) / span) * 100),
          tip: label, aria: label.replace(/ · /g, ', ') };
      })
    })),
    days: marks.marks,
    cuts: marks.cuts,
    now: 1,
    window: shownWin ? { from: (Math.max(start, shownWin.start) - start) / span, to: (shownWin.end - start) / span } : null
  };
}

// Why a window has no incident to list: busy-line ones hidden by the toggle, older than the loaded list, nothing probed
// then, nothing lost, or loss too small or brief to open one. `lost` / `sent` come from an hour of When it breaks,
// `state` from an Uptime block (that one target's block); either may be missing.
function emptyWindowText(s, win) {
  if (win.ids) return s.loading ? ['Loading', 'Looking for older incidents.'] : ['Older than the list', 'These incidents are not among the loaded ones.'];
  const hidden = s.showExpected ? 0 : s.all.filter((inc) => inc.expected && overlaps(inc, win)).length;
  if (hidden) return ['Only busy-line events here', `${hidden === 1 ? 'One incident' : `${hidden} incidents`} in this time ${hidden === 1 ? 'was' : 'were'} explained by a busy line. Show expected to list ${hidden === 1 ? 'it' : 'them'}.`];
  if (s.loading && s.more && win.start < (s.oldest ?? Infinity)) return ['Loading', 'Looking for older incidents.'];
  const oldest = !s.more && s.all.length >= CAP ? s.oldest : null;
  if (oldest !== null && win.start < oldest) return ['Older than the list', `Only the newest ${CAP} incidents are loaded, and this time is before them.`];
  if (win.sent === 0 || win.state === 'no_data') return ['No probes in this time', 'Nothing was probed then (Pengumon was not running), so there is nothing to list.'];
  if (win.sent > 0 && win.lost === 0) return ['Nothing failed in this time', `All ${win.sent.toLocaleString()} probes answered and no incident was open.`];
  if (win.state === 'ok') return ['Nothing failed in this time', 'No incident was open, and this target lost no probes.'];
  const lost = win.lost ? `${win.lost.toLocaleString()} of ${win.sent.toLocaleString()} probes were lost, ` : 'The probes lost here were ';
  return ['No incident in this time', `${lost}too few or too brief to count as an incident (they are in the loss figures, and short drops in the brief losses).`];
}

// The tag of an incident that belongs to a time that repeats (repeats.js): null for any other.
const repeatTag = (sentence) => (sentence ? { text: 'repeats', title: sentence } : null);

// One incident as the views draw it (`repeats`: repeatOf()).
function row(inc, repeats) {
  const level = levelOfIncident(inc);
  const active = inc.duration_seconds === null || inc.duration_seconds === undefined;
  const dur = durationOf(inc);
  return {
    id: inc.id,
    expected: !!inc.expected,
    title: titleOf(inc),
    status: active ? { level, word: 'Ongoing', icon: STATUS[level].icon, quiet: false }
      : { level, word: statusWord(inc), icon: STATUS[level].icon, quiet: true },
    when: { text: whenText(inc.start_time), title: localFormat(inc.start_time * 1000, { dateStyle: 'short', timeStyle: 'medium' }) },
    duration: { text: dur.text, title: dur.title, lost: dur.lost },
    cause: causeOf(inc),
    repeats: repeatTag(repeats.get(inc.id)),
    open: { action: 'inspectIncident', arg: inc.id, label: `${titleOf(inc)}: open the details` }
  };
}

// A span as the summary line says it: "40 s", "14 min", "1h 05m".
const spanText = (seconds) => (seconds < 60 ? `${Math.round(seconds)} s` : seconds < 3600 ? `${Math.round(seconds / 60)} min` : incidentDuration(seconds));

// One outage of 2 or more drops as the views draw it: the incident row's fields, a summary line, the label when it is set
// and the control that lists its drops (the rows after it, `drops`, are in the view model only while it is open).
function outageRow(o, members, complete, maintenance, repeats) {
  const level = o.severity === 'critical' ? 'crit' : 'warn';
  const open = openOutages.has(o.id);
  const down = o.down_seconds > 0 ? ` · down ${spanText(o.down_seconds)}` : '';
  const loaded = complete ? '' : ` (${members.length} loaded)`;
  const stateNote = o.ongoing ? 'Ongoing' : o.settling ? 'may continue' : null;
  const span = incidentDuration(o.duration_seconds);
  return {
    id: `o${o.id}`,
    kind: 'outage',
    expected: false,
    title: o.title,
    status: { level, word: level === 'crit' ? 'Outage' : 'Degraded', icon: STATUS[level].icon, quiet: !o.ongoing },
    when: { text: whenText(o.start_time), title: localFormat(o.start_time * 1000, { dateStyle: 'short', timeStyle: 'medium' }) },
    duration: { text: o.ongoing ? `${span} so far` : span, lost: false,
      title: `From the first drop's start to the last drop's end, ${span}, with the time between the drops. Down: the time a drop was critical.` },
    cause: o.places.map((p) => CAUSE_SHORT[p] || p).join(' · '),
    summary: `${o.drops} drops${down}${loaded}`,
    state: stateNote,
    maintenance: o.likely_maintenance ? { text: 'likely maintenance',
      title: `Started between ${maintenance.start} and ${maintenance.end} at the provider: often planned work. Only a label: the downtime counts in full.` } : null,
    repeats: repeatTag(members.map((m) => repeats.get(m.id)).find(Boolean)),
    toggle: { action: 'toggleOutage', arg: o.id, expanded: open,
      label: `${o.title}: ${open ? 'hide' : 'show'} its ${o.drops} drops` },
    open: { action: 'toggleOutage', arg: o.id, label: `${o.title}: ${open ? 'hide' : 'show'} its ${o.drops} drops` },
    drops: open ? members.map((m) => ({ ...row(m, repeats), kind: 'drop' })) : []
  };
}

// The rows of the list from the incidents loaded and the outages read (`s.outages`): an incident is a row, the drops of an
// outage of 2 or more are one row (placed at its start), newest first. `matches`: whether an incident passes the filter and
// the time window; an outage passes when any drop does (and then lists all of them). An outage with drops not loaded yet is
// held back while there is more to load (list.js loads them), and shown with what is loaded at the end of the list.
function buildRows(s, visible, matches, maintenance) {
  const groups = new Map();
  (s.outages || []).filter((o) => o.drops >= 2).forEach((o) => o.incident_ids.forEach((id) => groups.set(id, o)));
  const repeats = repeatOf(s.repeats);
  const byId = new Map(s.all.map((inc) => [inc.id, inc]));
  const seen = new Set();
  const found = [];
  visible.forEach((inc) => {
    const o = groups.get(inc.id);
    if (!o) {
      if (matches(inc)) found.push({ at: inc.start_time, row: () => row(inc, repeats) });
      return;
    }
    if (seen.has(o.id)) return;
    seen.add(o.id);
    const members = o.incident_ids.map((id) => byId.get(id)).filter(Boolean);
    const complete = members.length === o.incident_ids.length;
    if (!complete && s.more) return;
    if (members.some(matches)) found.push({ at: o.start_time, row: () => outageRow(o, members, complete, maintenance, repeats) });
  });
  return found.sort((a, b) => b.at - a.at);
}

// The view model from the card's state `s` ({all, query, pageSize, page, showExpected, window, totals, more, loading,
// oldest}) and the moment: { timeline, window, list: {rows, empty}, frame, page, total } (page: the current page, kept inside the
// pages there are). `window` is the bar naming the time another panel picked (its element has data-role="window": the
// model focuses it when the panel is opened from another one); `frame` is what the header and footer show.
export function present(s, nowMs) {
  const visible = s.showExpected ? s.all : s.all.filter((inc) => !inc.expected);
  const maintenance = s.maintenance || { start: '00:00', end: '06:00' };
  const matches = (inc) => {
    if (s.window && !overlaps(inc, s.window)) return false;
    return !s.query || (inc.title && inc.title.toLowerCase().includes(s.query))
      || (inc.description && inc.description.toLowerCase().includes(s.query))
      || (inc.minor && `minor ${titleOf(inc)}`.toLowerCase().includes(s.query))
      || (inc.severity && inc.severity.toLowerCase().includes(s.query))
      || (inc.cause_code && inc.cause_code.toLowerCase().includes(s.query));
  };
  const everything = buildRows(s, visible, () => true, maintenance);
  const filtered = s.query || s.window ? buildRows(s, visible, matches, maintenance) : everything;
  const totalCount = filtered.length;
  const totalPages = Math.max(1, Math.ceil(totalCount / s.pageSize));
  const page = Math.min(s.page, totalPages);

  // the incidents behind the rows: the server's count when it gave one, else what is loaded so far ("+" while there may be more)
  const known = s.totals;
  const unfiltered = !s.query && !s.window;
  const knownShown = known ? (s.showExpected ? known.total : known.total - known.expected) : null;
  const incidentCount = knownShown !== null ? knownShown : visible.length;
  const grouped = everything.length !== visible.length; // (rows are fewer than incidents once an outage has 2 or more drops)
  // the total shown, where a total appears, while more is still to load (unfiltered): rows are known only as far as loaded
  const shownTotal = !grouped && knownShown !== null && unfiltered && s.more ? Math.max(totalCount, knownShown) : totalCount;
  const plus = s.more && unfiltered && (grouped || knownShown === null) ? '+' : '';
  // the list holds the newest CAP incidents; when the history has more, say so (the count above is the server's real one)
  const capped = !s.more && s.all.length >= CAP && (!known || known.total > s.all.length);
  const capNote = !capped ? '' : `Only the newest ${CAP} incidents are listed${known ? ` (of ${known.total.toLocaleString()} recorded)` : ''}. Older ones are in the ISP dossier (up to 30 days), the reliability report (up to 90 days) and the API (/api/incidents with since, limit and offset).`;
  // the list holds the newest CAP incidents: a fixed range may reach back past the oldest one loaded, and holds more than the timeline shows
  const timelineNote = s.timelineRange && s.timelineRange !== 'all' && s.timelineDays > 7 && !s.more && s.all.length >= CAP && s.oldest !== null && s.oldest > nowMs / 1000 - s.timelineDays * DAY
    ? `The timeline shows the newest ${CAP} incidents, from ${localFormat(s.oldest * 1000, { month: 'short', day: 'numeric' })}: this range holds more.` : '';
  const expectedCount = known ? known.expected : s.all.filter((inc) => inc.expected).length;

  const startIdx = (page - 1) * s.pageSize;
  const endIdx = Math.min(startIdx + s.pageSize, totalCount);
  const items = filtered.slice(startIdx, endIdx).map((f) => f.row());
  // an open outage's drops follow its row (they are not rows of the pager)
  const rows = items.flatMap((r) => [r, ...(r.drops || [])]);
  let empty = null;
  if (!items.length) {
    const [head, text] = s.query ? ['Nothing to show', 'No incident matches the filter.']
      : s.window ? emptyWindowText(s, s.window) : ['Nothing to show', 'No network incidents recorded.'];
    empty = { head, text, icon: 'ok' };
  }
  const windowIncidents = s.window ? visible.filter(matches).length : 0;
  return {
    timeline: timeline(visible, s.window, nowMs, s.timelineDays || 7),
    spikes: presentSpikes(s.spikes),
    brief: presentBrief(s.brief),
    repeats: presentRepeats(s.repeats, nowMs),
    window: s.window ? { label: s.window.label, found: windowIncidents === 1 ? '1 incident' : `${windowIncidents} incidents`,
      clear: { action: 'clearIncidentWindow', label: 'Show all', icon: 'close' } } : null,
    list: { rows, empty },
    page,
    total: totalCount,
    frame: {
      cap: [capNote, timelineNote].filter(Boolean).join(' '),
      count: capped ? `${incidentCount.toLocaleString()} recorded events · newest ${CAP} listed`
        : grouped ? `${everything.length}${s.more ? '+' : ''} events · ${incidentCount} incidents`
        : `${incidentCount}${s.more && knownShown === null ? '+' : ''} recorded events`,
      expected: { hidden: expectedCount === 0, text: `${s.showExpected ? 'Hide' : 'Show'} ${numText(expectedCount)} expected`, pressed: s.showExpected },
      info: totalCount === 0 ? 'Showing 0 events'
        : `Showing ${startIdx + 1}–${endIdx} of ${shownTotal}${plus} events${s.query || s.window ? ' (filtered)' : ''}${capped ? `, from the newest ${CAP} incidents` : ''}`,
      pageNum: `Page ${page} of ${totalPages}`,
      first: page <= 1, prev: page <= 1,
      next: page >= totalPages && !s.more, last: page >= totalPages && !s.more
    }
  };
}

// Made-up incidents for the parity test of the card's views: an ongoing incident, a degraded one with a loss span, an expected
// busy-line event, an outage of 3 drops (open, with the maintenance label) and a window naming an hour.
export function fixture() {
  const now = Date.now() / 1000;
  const inc = (id, extra) => ({ id, title: `Example incident ${id}`, severity: 'warning', cause: 'gateway', expected: false, description: '', start_time: now - 3600 * id, end_time: now - 3600 * id + 120,
    duration_seconds: 120, loss_seconds: 90, ...extra });
  const all = [
    inc(1, { title: 'Example outage', severity: 'critical', end_time: null, duration_seconds: null, loss_seconds: null }),
    inc(2, { cause: 'line' }),
    inc(3, { title: 'Example busy line', cause: 'load', expected: true, duration_seconds: 600, end_time: now - 3600 * 3 + 600, loss_seconds: 0 }),
    // three drops of one provider event, the first inside the maintenance hours
    inc(11, { title: 'Example line drop', severity: 'critical', cause: 'line', start_time: now - 3600 * 2, end_time: now - 3600 * 2 + 600, duration_seconds: 600 }),
    inc(12, { title: 'Example line drop', severity: 'critical', cause: 'line', start_time: now - 3600 * 2 + 900, end_time: now - 3600 * 2 + 1200, duration_seconds: 300 }),
    inc(13, { title: 'Example ISP loss', cause: 'isp', start_time: now - 3600 * 2 + 1500, end_time: now - 3600 * 2 + 1560, duration_seconds: 60 })
  ];
  const outages = [{ id: 11, start_time: now - 3600 * 2, end_time: now - 3600 * 2 + 1560, ongoing: false, settling: false, duration_seconds: 1560,
    down_seconds: 900, affected_seconds: 1260, drops: 3, critical_drops: 2, severity: 'critical', places: ['line', 'isp'], title: 'Example line drop',
    cause_code: 'access_line_drop', likely_maintenance: true, incident_ids: [11, 12, 13] }];
  openOutages.add(11);
  const win = { start: now - 4 * 3600, end: now, label: 'Example hour', lost: 3, sent: 60 };
  // five days of spikes and brief losses, the first cut by the range, one day with none
  const day = (k, count, hours = 24, partial = false) => ({ day: `2026-01-0${k}`, start: 0, end: 0, partial, hours, count });
  const spikes = { window_start: now - 4.5 * DAY, window_end: now, incident_after_seconds: 120, count: 9, expected: 1,
    by_stage: [{ stage: 'isp', count: 6 }, { stage: 'router', count: 3 }], days: [day(1, 2, 12, true), day(2, 4), day(3, 0), day(4, 1), day(5, 2, 9, true)] };
  const repeats = [{ id: '292-2', time: '04:52', rhythm: 'every second day', text: 'a short loss while a device at home (Example speaker) uploads and downloads heavily; probably not your provider.',
    seen_text: 'Seen 9 of the last 9 expected days', last_at: now - 3600 * 2, incident_ids: [2, 12], brief_losses: 7, hidden: false },
  { id: '700-1', time: '11:40', rhythm: 'every day', text: 'a short loss. The cause is not known.', seen_text: 'Seen 12 of the last 13 expected days', last_at: now, incident_ids: [], brief_losses: 12, hidden: true }];
  const vm = present({ all, repeats, query: '', pageSize: 10, page: 1, showExpected: true, window: win, totals: null, more: false, loading: false, oldest: null,
    outages, spikes, brief: { ...spikes, incident_after_seconds: 15, count: 4, during_burst: 1, days: [day(1, 1, 12, true), day(2, 0), day(3, 2), day(4, 0), day(5, 1, 9, true)].map((d, k) => ({ ...d, during_burst: k === 2 ? 1 : 0 })) },
    maintenance: { start: '00:00', end: '06:00' } }, now * 1000);
  openOutages.delete(11);
  return vm;
}

// ---------- the card ----------

function state() {
  return { all: allRawIncidents, query: incidentSearchQuery, pageSize: incidentPageSize, page: incidentCurrentPage, showExpected: showExpectedIncidents,
    window: incidentWindow, timelineDays: timelineDays(), timelineRange, totals: totalCounts(), more: hasMore(), loading: isLoading(), oldest: oldestLoaded(),
    outages: loadedOutages(), spikes: spikeData(spikeHours()), brief: briefData(spikeHours()), repeats: repeatData(), maintenance: { start: val(settingsValues(), 'incidents.maintenance_start', '00:00'), end: val(settingsValues(), 'incidents.maintenance_end', '06:00') } };
}

// Draws the card and its frame from the state now.
function render() {
  if (!card) return;
  const vm = present(state(), Date.now());
  incidentCurrentPage = vm.page;
  lastTotal = vm.total;
  card.update(vm);
  const f = vm.frame;
  const set = (id, fn) => { const el = document.getElementById(id); if (el) fn(el); };
  set('incidentCountBadge', (el) => { el.textContent = f.count; });
  set('btnToggleExpected', (el) => {
    el.hidden = f.expected.hidden;
    el.innerHTML = `${icon('busy')}${f.expected.text}`;
    el.setAttribute('aria-pressed', String(f.expected.pressed));
    el.title = 'Incidents explained by a busy line (expected, not a fault)';
  });
  set('incidentCapNote', (el) => { el.hidden = !f.cap; el.textContent = f.cap; });
  set('incidentPaginationInfo', (el) => { el.textContent = f.info; });
  set('incidentPageNum', (el) => { el.textContent = f.pageNum; });
  set('btnPageFirst', (el) => { el.disabled = f.first; });
  set('btnPagePrev', (el) => { el.disabled = f.prev; });
  set('btnPageNext', (el) => { el.disabled = f.next; });
  set('btnPageLast', (el) => { el.disabled = f.last; });
}

export function initIncidentsCard(section) {
  root = section.querySelector('.panel-b');
  card = createCard({ panel: 'incidents', root, standard, fixture });
  markRange();
  bindSpikes(render);
  bindRepeats(render);
  onRetentionChange(() => { markRange(); render(); loadSince(loadStart()); reloadSpikes(); });
  document.addEventListener('zonechange', () => { render(); reloadSpikes(); loadRepeats(true); }); // the times, the timeline's days, the spike bars and the repeating times are on the page's clock
  everyWhileVisible(render, 60000); // the timeline's "now", ongoing bars and "Today 14:02" labels move with the clock
}

// The start of the timeline's window (epoch seconds): the list loads back to it (panel.js). A range is a rolling window ending
// now; All reaches the oldest stored incident (from the oldest one loaded, on the midnight before it), and never further back
// than the incidents are kept.
function timelineStart(nowMs = Date.now()) {
  const opt = options().find((o) => o.id === timelineRange) || options()[0];
  const now = nowMs / 1000;
  if (opt.id !== 'all') return now - opt.seconds;
  const oldest = oldestLoaded();
  const earliest = now - opt.seconds;
  if (oldest === null) return Math.max(earliest, now - 30 * DAY);
  return Math.max(earliest, nextMidnight(oldest * 1000) / 1000 - DAY);
}
// How far back the list must load for the timeline's range: the range's start, and for All the whole retention (the draw then
// starts at the oldest incident there is, timelineStart).
export function loadStart(nowMs = Date.now()) {
  const opt = options().find((o) => o.id === timelineRange) || options()[0];
  return nowMs / 1000 - opt.seconds;
}
// The latency spikes of the timeline's range, read again (panel.js: when the incidents change; here: a range, a zone).
const spikeHours = () => Math.round((options().find((o) => o.id === timelineRange) || options()[0]).seconds / 3600);
export const reloadSpikes = () => loadSpikes(spikeHours());
const timelineDays = () => (Date.now() / 1000 - timelineStart()) / DAY;

// A range on the timeline: the list reaches back that far, then the card is drawn.
function markRange() {
  const list = options();
  if (!list.some((o) => o.id === timelineRange)) timelineRange = '7d'; // (a retention that no longer keeps the range)
  const host = document.getElementById('incidentRanges');
  if (host) fillRangeSelect(host, { options: list, value: timelineRange, action: 'setIncidentDays', label: 'Timeline window' });
}

function setTimelineRange(id) {
  if (id === timelineRange || !options().some((o) => o.id === id)) return;
  timelineRange = id;
  markRange();
  render();
  loadSince(loadStart()); // older than what is loaded: load back to it (list.js re-renders)
  reloadSpikes();
}

// Lists the drops of an outage under its row, or hides them again.
function toggleOutage(id) {
  if (openOutages.has(id)) openOutages.delete(id);
  else openOutages.add(id);
  render();
}

function toggleExpectedIncidents() {
  showExpectedIncidents = !showExpectedIncidents;
  incidentCurrentPage = 1;
  render();
}

export function updateIncidentsTable(incidents) {
  if (incidents) {
    allRawIncidents = incidents;
  }
  render();
}

// The incidents overlapping a stretch of time, from a cell of another panel (When it breaks, Uptime): the list shows only
// those, the timeline marks the stretch, and the panel comes into view (on a phone its tab is opened first).
function showIncidentWindow(win) {
  incidentWindow = win;
  incidentCurrentPage = 1;
  render();
  if (!win) return;
  loadSince(win.start); // older than what is loaded: load back to it (list.js re-renders)
  const section = document.querySelector('[data-panel=incidents]');
  if (!section) return;
  const reveal = () => requestAnimationFrame(() => {
    const smooth = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    // the section is display: contents (style.css), so the card inside it is what has a place on the page
    (section.querySelector('.panel') || section).scrollIntoView({ block: 'start', behavior: smooth ? 'smooth' : 'auto' });
    root.querySelector('[data-role="window"]')?.focus({ preventScroll: true });
  });
  const tab = (section.dataset.tab || '').split(/\s+/)[0];
  // on a phone the panel's tab opens first; tabs.js shows it on hashchange, so the scroll waits for that
  if (section.hidden && tab && location.hash !== `#${tab}`) {
    window.addEventListener('hashchange', reveal, { once: true });
    location.hash = tab;
  } else reveal();
}

// "Show the 9": only the incidents of this repeating time, loaded back to its first one, under the bar that says so.
function showRepeat(id) {
  const r = repeatData().find((x) => x.id === id);
  if (!r) return;
  incidentWindow = { start: r.first_at, end: r.last_at, label: `“${nameOf(r)}”`, ids: new Set(r.incident_ids) };
  incidentCurrentPage = 1;
  render();
  loadSince(r.first_at - 1);
  root.querySelector('[data-role="window"]')?.focus({ preventScroll: true });
}

// "Hide this" and "Show" of the repeating times; the button pressed goes away, so the focus moves to its counterpart.
async function setRepeatsHidden(ids, hidden) {
  try {
    await hideRepeats(ids, hidden);
  } catch (err) {
    toast(`Could not ${hidden ? 'hide' : 'show'} it: ${err.message}`);
    return;
  }
  if (hidden && incidentWindow?.ids) showIncidentWindow(null);
  root.querySelector(`[data-action="${hidden ? 'unhideRepeats' : 'hideRepeat'}"]`)?.focus({ preventScroll: true });
}

let searchTimer = null;
function handleIncidentSearch(query) {
  incidentSearchQuery = (query || '').trim().toLowerCase();
  incidentCurrentPage = 1;
  // a keystroke a moment after the last one is not drawn: the table is rebuilt once the typing pauses
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    render();
    if (incidentSearchQuery && hasMore()) loadAll(); // a search looks through everything the list can hold (list.js re-renders)
  }, 150);
}

function changeIncidentPageSize(val) {
  incidentPageSize = parseInt(val, 10) || 10;
  incidentCurrentPage = 1;
  render();
}

// How many incidents the filter, the window and the toggle leave (all pages).
let lastTotal = null; // vm.total of the last render
const filteredCount = () => (lastTotal === null ? present(state(), Date.now()).total : lastTotal);

function gotoIncidentPage(action, loaded = false) {
  const filtered = filteredCount();
  const totalPages = Math.max(1, Math.ceil(filtered / incidentPageSize));
  // past the last loaded page: load the older ones first (the last page is the oldest there is)
  if (!loaded && hasMore() && (action === 'last' || (action === 'next' && incidentCurrentPage >= totalPages))) {
    // a last page that was not full is filled first (the new rows continue it); stepping on would skip them
    const partial = action === 'next' && filtered < totalPages * incidentPageSize;
    (action === 'last' ? loadAll() : loadMore()).then(() => (partial ? render() : gotoIncidentPage(action, true)));
    return;
  }

  if (action === 'first') incidentCurrentPage = 1;
  else if (action === 'prev') incidentCurrentPage = Math.max(1, incidentCurrentPage - 1);
  else if (action === 'next') incidentCurrentPage = Math.min(totalPages, incidentCurrentPage + 1);
  else if (action === 'last') incidentCurrentPage = totalPages;
  else if (typeof action === 'number') incidentCurrentPage = Math.min(totalPages, Math.max(1, action));

  render();
}

// A probe count from a cell's data-* attribute, left out when the cell does not carry one.
const count = (el, key) => (el.dataset[key] === undefined ? {} : { [key]: Number(el.dataset[key]) });

// The actions this card's markup names (see dispatch.js).
registerActions('click', {
  gotoIncidentPage: (el) => gotoIncidentPage(el.dataset.arg),
  // markup of other panels names this one: data-start / data-end (epoch seconds), data-label, data-lost / data-sent, data-state
  showIncidentWindow: (el) => showIncidentWindow({ start: Number(el.dataset.start), end: Number(el.dataset.end),
    label: el.dataset.label, state: el.dataset.state, ...count(el, 'lost'), ...count(el, 'sent') }),
  clearIncidentWindow: () => showIncidentWindow(null),
  toggleExpectedIncidents: () => toggleExpectedIncidents(),
  toggleOutage: (el) => toggleOutage(Number(el.dataset.arg)),
  showRepeat: (el) => showRepeat(el.dataset.arg),
  hideRepeat: (el) => setRepeatsHidden([el.dataset.arg], true),
  unhideRepeats: () => setRepeatsHidden(repeatData().filter((r) => r.hidden).map((r) => r.id), false)
});
registerActions('input', {
  handleIncidentSearch: (el) => handleIncidentSearch(el.value)
});
registerActions('change', {
  setIncidentDays: (el) => setTimelineRange(el.value),
  changeIncidentPageSize: (el) => changeIncidentPageSize(el.value)
});
