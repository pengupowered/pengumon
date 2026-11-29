// The first run's second step, "Check your network path": the path discovery found, grouped as your home, your provider
// (collapsed) and beyond, with three answers: Use this path (the path editor's Apply, with the draft as found), Edit… (the
// path editor, opened on that draft: the button's own data-action) and Decide later (the dashboard's banner stays as the
// reminder). Shown only while no path was ever applied (revision 0), to someone who may edit. The discovery is the one the
// dashboard's own first-run banner starts (once per server process: POST /api/discovery with first_run), so the two
// never run twice; with no draft yet the step shows it running.

import { registerActions } from '../../js/dispatch.js';
import { accessKnown, canEdit } from '../../js/view-only.js';
import { errorText, fetchPath, startFirstRunDiscovery, waitDiscovery } from '../../js/path-api.js';
import { autoLink, markJoined, payloadOf } from '../../js/path-payload.js';
import { request } from '../../js/api.js';
import { escapeHtml as e } from '../../js/escape.js';
import { icon } from '../../js/dom.js';
import { closeModal } from '../../js/modal.js';

const $ = (id) => document.getElementById(id);

let shown = false; // the step is on screen
let seq = 0; // the newest begin(): a discovery answer for an older one is dropped
let run = null; // { path, id, hops } once discovery finished with a draft
let applying = false;

const CONFIDENCE = { high: ['Sure', 'good'], likely: ['Likely', ''], unknown: ['Unsure', 'warn'] };
const confWord = (level) => (CONFIDENCE[level] || CONFIDENCE.unknown);
const chip = (text, st = '') => `<span class="chip${st ? ` st st-${st}` : ''}">${e(text)}</span>`;

// What a group says about its stops: Sure only when every stop is, Unsure when any is.
function groupConfidence(hops) {
  if (hops.some((h) => !CONFIDENCE[h.confidence] || h.confidence === 'unknown')) return confWord('unknown');
  return hops.every((h) => h.confidence === 'high') ? confWord('high') : confWord('likely');
}

function rowHtml(h) {
  const [word, st] = confWord(h.confidence);
  const notes = [];
  if (h.family === 6 || String(h.address).includes(':')) notes.push(chip('IPv6'));
  if (h.enabled === false) notes.push(chip('Paused'));
  if (h.status === 'gone') notes.push(chip('Not found this time, kept'));
  const sure = h.confidence ? chip(word, st) : '';
  return `<li><span class="nm">${e(h.name)}${notes.length ? ` ${notes.join(' ')}` : ''}</span><span class="ad">${e(h.address)}</span>${sure}</li>`;
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function groupHtml({ icon: name, title, sub, hops, collapsed = false }) {
  if (!hops.length) return '';
  const [word, st] = groupConfidence(hops);
  const rows = `<ul class="pg-rows">${hops.map(rowHtml).join('')}</ul>`;
  let body = rows;
  if (collapsed) {
    const v6 = hops.filter((h) => h.family === 6 || String(h.address).includes(':')).length;
    const split = v6 ? ` · ${hops.length - v6} over IPv4, ${v6} over IPv6` : '';
    body = `<details class="pg-more" id="accessPathProvider"><summary>Show the ${plural(hops.length, 'provider stop')}${split}</summary>${rows}</details>`;
  }
  return `<div class="pg"><div class="pg-h"><span class="pg-ic">${icon(name)}</span><div><div class="pg-t">${e(title)}</div><div class="pg-s">${e(sub)}</div></div>${chip(word, st)}</div>${collapsed ? body : rows}</div>`;
}

// The draft's hops as three groups by role (the server's `category`), and a fourth for the other stops the path keeps.
function groupsHtml(hops) {
  const by = (...cats) => hops.filter((h) => cats.includes(h.category));
  const home = by('local', 'gateway');
  const provider = by('isp');
  const beyond = by('public');
  const other = hops.filter((h) => !['local', 'gateway', 'isp', 'public'].includes(h.category));
  return groupHtml({ icon: 'home', title: 'Your home', sub: `${plural(home.length, 'stop')} · your router and the modem or gateway behind it`, hops: home })
    + groupHtml({ icon: 'isp', title: 'Your provider', sub: `${plural(provider.length, 'stop')} · the routers between your home and the internet`, hops: provider, collapsed: true })
    + groupHtml({ icon: 'globe', title: 'Beyond', sub: `${plural(beyond.length, 'stop')} · public servers (DNS) that tell you the internet is reachable`, hops: beyond })
    + groupHtml({ icon: 'path', title: 'Also watched', sub: `${plural(other.length, 'stop')} · kept from the path you had`, hops: other });
}

function waiting(text) {
  $('accessSetupPathLead').textContent = 'Pengumon is tracing the way from this computer to the internet. It takes a few seconds.';
  $('accessSetupPathBody').innerHTML = `<div class="as-wait" role="status">${icon('route')}<span id="accessPathProgress">${e(text)}</span></div><div class="skel-stack" aria-hidden="true"><div class="skel line" style="width:90%"></div><div class="skel line" style="width:70%"></div></div>`;
}

function setButtons({ use, edit, arg = '' }) {
  $('btnPathUse').disabled = !use;
  $('btnPathEdit').disabled = !edit;
  $('btnPathEdit').dataset.arg = arg;
}

function failed(text) {
  run = null;
  $('accessSetupPathLead').textContent = 'Pengumon could not trace your network path.';
  $('accessSetupPathBody').innerHTML = `<div class="result st-warn">${icon('warn')}<span>${e(text)} Until you apply a path, Pengumon probes its default targets. <b>Edit…</b> opens the path editor, where you can rediscover or set the path by hand, and <b>Decide later</b> leaves it for now: the dashboard keeps a reminder.</span></div>`;
  $('accessSetupPathFine').hidden = true;
  setButtons({ use: false, edit: true, arg: '' });
}

function ready(path, id, draft) {
  const hops = (draft.hops || []).slice().sort((a, b) => a.position - b.position);
  run = { path, id, hops };
  const found = hops.filter((h) => h.status !== 'gone').length;
  const homeFound = hops.some((h) => h.category === 'local' || h.category === 'gateway');
  $('accessSetupPathLead').innerHTML = homeFound
    ? `Pengumon traced the way from this computer to the internet and found <b>${plural(found, 'stop')}</b>. It will watch all of them, once a second by default. Only traces to public DNS servers left your computer; nothing was looked up about who runs each stop.`
    : `Pengumon traced the way to the internet and found <b>${plural(found, 'stop')}</b>, but <b>could not find your router</b>: only public servers answered. You can use this path, or edit it first.`;
  $('accessSetupPathBody').innerHTML = groupsHtml(hops);
  $('accessSetupPathFine').hidden = false;
  setButtons({ use: true, edit: true, arg: `discovery:${id}` });
}

// Shows the step. Resolves true when it is shown, false when there is nothing to review (a path was applied before, or
// this browser cannot edit): the caller then closes the dialog.
export async function beginPathStep() {
  const mine = ++seq;
  await accessKnown;
  if (!canEdit()) return false;
  let path;
  try { path = await fetchPath(); } catch (_) { return false; }
  if (mine !== seq || path.revision !== 0) return false;
  $('accessSetupForm').hidden = true;
  $('accessSetupPathStep').hidden = false;
  $('accessSetupTitle').textContent = 'Check your network path';
  $('accessSetupModal').setAttribute('aria-describedby', 'accessSetupPathLead');
  $('accessSetupPathError').textContent = '';
  shown = true;
  run = null;
  setButtons({ use: false, edit: false });
  waiting('Tracing the hops to the internet.');
  $('btnPathLater').focus();
  try {
    const id = await startFirstRunDiscovery();
    if (!id) { if (mine === seq) failed('The trace is no longer available.'); return true; }
    const result = await waitDiscovery(id, (text) => { const el = $('accessPathProgress'); if (el && mine === seq) el.textContent = text; });
    if (mine !== seq) return true;
    if (result.state === 'done' && result.draft && (result.draft.hops || []).length) ready(path, id, result.draft);
    else failed(result.progress ? `${result.progress}.`.replace(/\.\.$/, '.') : 'The trace did not finish.');
  } catch (err) {
    if (mine === seq) failed(err.unavailable ? 'Discovery is not available in this version.' : `${String(err.message || 'The trace did not run.').replace(/\.$/, '')}.`);
  }
  return true;
}

export const isPathStep = () => shown;

export function leavePathStep() {
  seq += 1;
  shown = false;
  run = null;
  closeModal('accessSetupModal');
}

// Use this path: the draft as found, applied the way the path editor's Apply does (PUT /api/path against the revision the
// draft was made on); the dashboard then reloads to draw the new path from the start.
async function usePath() {
  if (!run || applying) return;
  applying = true;
  const label = $('btnPathUse').querySelector('span');
  setButtons({ use: false, edit: false });
  label.textContent = 'Applying…';
  $('accessSetupPathError').textContent = '';
  try {
    const hops = run.hops.map((h) => ({ ...h }));
    markJoined(hops);
    const matches = run.path.device_matches || {};
    hops.forEach((h) => autoLink(h, matches[h.id]));
    const res = await request('/api/path', { method: 'PUT', json: { base_revision: run.path.revision, hops: payloadOf(hops) }, parse: false });
    if (res.status === 409) throw new Error('The path was changed elsewhere (another tab or device) after this step opened. Close this and use Edit on Path health.');
    if (!res.ok) throw new Error(errorText(res));
    $('accessSetupPathError').textContent = '';
    $('accessSetupPathLead').textContent = 'Applied. The new path is probed from now on; the dashboard reloads to show it.';
    setTimeout(() => location.reload(), 600);
  } catch (err) {
    $('accessSetupPathError').textContent = `Nothing was applied. ${err.message}`;
    setButtons({ use: !!run, edit: !!run, arg: run ? `discovery:${run.id}` : '' });
    label.textContent = 'Use this path';
  } finally {
    applying = false;
  }
}

registerActions('click', {
  accessPathUse: () => usePath(),
  accessPathLater: () => leavePathStep()
});

// Edit…: the button names openPathEditor (path editor, lazy) itself; this makes room for it first.
$('btnPathEdit').addEventListener('click', () => { if (!$('btnPathEdit').disabled) leavePathStep(); });
