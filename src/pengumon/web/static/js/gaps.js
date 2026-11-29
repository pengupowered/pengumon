// A reading a device would not give, or gave only roughly (owner's choice, 2026-11-18, option B): the card shows a small
// chip where the figure would be ("– Not read", "– Not given", or "≈ About" after a guessed figure), and the chip opens
// why, what to change and since when. The reasons are the snapshot's `gaps` (capabilities.Gap, carried by
// devices/monitors.py): reading name -> {kind, why, fix, since, since_start}. They are Pengumon's own fixed words, so a
// viewer sees them as they are; the "Change the sign-in" button is an edit control (data-needs-edit).
//
// The chip carries the device id and the reading name; the popover reads the gap from the device's latest snapshot on
// the bus (device-feed.js, `device:<id>`), so it always says what the card shows.

import { bus } from './bus.js';
import { formatClock, localFormat } from './clock.js';
import { registerActions } from './dispatch.js';
import { escapeHtml } from './escape.js';
import { placeNear } from './help.js';

// What a chip says, per kind; and what each reading is called in the popover's title.
const CHIP = { refused: 'Not read', absent: 'Not given', approximate: 'About' };
const NAMES = { cpu: 'CPU', mem: 'Memory', clients: 'The client count', wired: 'The wired count' };
const TITLE = {
  refused: (n) => `${n} isn't read`,
  absent: (n) => `${n} isn't reported`,
  approximate: (n) => `${n} is approximate`
};
const FIX = { refused: 'To fix', absent: 'To get it', approximate: 'To make it exact' };
const KINDS = new Set(Object.keys(CHIP));

// The gap of reading `name` in a snapshot, or null (none, or a kind this page does not know).
function gapOf(snap, name) {
  const g = snap && snap.gaps && snap.gaps[name];
  return g && KINDS.has(g.kind) && typeof g.why === 'string' ? g : null;
}

// Every gap of a snapshot, in the card's order, for a list (the device's card in Settings): [{name, title, word, kind,
// why, fix, fixLabel}].
export function gapList(snap) {
  return Object.keys(NAMES).map((name) => [name, gapOf(snap, name)]).filter(([, g]) => g)
    .map(([name, g]) => ({ name, kind: g.kind, title: TITLE[g.kind](NAMES[name]), word: CHIP[g.kind], why: g.why, fix: g.fix || null, fixLabel: FIX[g.kind] }));
}

// The chip's view model for a reading: {device, name, kind, word, title}, or null when the reading has no gap.
export function gapChip(device, name, snap) {
  const g = gapOf(snap, name);
  if (!g) return null;
  const what = NAMES[name] || name;
  return { device, name, kind: g.kind, word: CHIP[g.kind], title: `${TITLE[g.kind](what)}: show why` };
}

// The chip's markup (a button; a view puts it where the figure goes, or after a guessed figure).
export function gapChipHtml(c) {
  const sign = c.kind === 'approximate' ? '≈' : '–';
  return `<button type="button" class="gap-chip gap-${escapeHtml(c.kind)}" data-action="showGap" data-arg="${escapeHtml(c.device)}" data-arg2="${escapeHtml(c.name)}" aria-haspopup="dialog" aria-expanded="false" title="${escapeHtml(c.title)}"><span aria-hidden="true">${sign}</span> ${escapeHtml(c.word)}</button>`;
}

// When a gap began, in words: since Pengumon's first reading of the device, or since a time (with the weekday when it
// is not from today's last 20 hours).
function sinceText(g, now = Date.now()) {
  if (typeof g.since !== 'number') return '';
  const ms = g.since * 1000;
  const at = now - ms < 20 * 3600 * 1000 ? formatClock(ms) : `${localFormat(ms, { weekday: 'short' })} ${formatClock(ms)}`;
  return g.since_start ? `Since Pengumon started reading the device (${at})` : `Since ${at}`;
}

// --- the popover a chip opens ----------------------------------------------------------------------------------------

let pop = null;
let anchor = null;

function ensurePop() {
  if (pop) return pop;
  pop = document.createElement('div');
  pop.id = 'gapPopover';
  pop.className = 'src-pop gap-pop';
  pop.setAttribute('role', 'dialog');
  pop.hidden = true;
  document.body.appendChild(pop);
  return pop;
}

function closeGap(focusBack = false) {
  if (anchor) {
    anchor.setAttribute('aria-expanded', 'false');
    if (focusBack && anchor.isConnected) anchor.focus();
    anchor = null;
  }
  if (pop) pop.hidden = true;
}

function showGap(button) {
  if (anchor === button) {
    closeGap();
    return;
  }
  const device = button.dataset.arg;
  const name = button.dataset.arg2;
  const g = gapOf(bus.last(`device:${device}`), name);
  if (!g) return;
  closeGap();
  const title = TITLE[g.kind](NAMES[name] || name);
  const since = sinceText(g);
  const p = ensurePop();
  p.setAttribute('aria-label', title);
  p.innerHTML = `<b class="src-pop-t">${escapeHtml(title)}</b>
    <p class="gap-pop-why">${escapeHtml(g.why)}</p>
    ${g.fix ? `<p class="gap-pop-k">${FIX[g.kind]}</p><p class="gap-pop-fix">${escapeHtml(g.fix)}</p>` : ''}
    ${since ? `<p class="gap-pop-since">${escapeHtml(since)}</p>` : ''}
    ${g.kind === 'absent' ? '' : `<p class="src-pop-acts"><button type="button" class="btn sm outline" data-action="openDeviceSetup" data-arg="${escapeHtml(device)}" data-needs-edit>Change the sign-in</button></p>`}`;
  p.hidden = false;
  anchor = button;
  button.setAttribute('aria-expanded', 'true');
  placeNear(p, button, 340);
}

export function initGaps() {
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && anchor) closeGap(true); });
  document.addEventListener('click', (ev) => {
    if (!anchor) return;
    const t = ev.target instanceof Element ? ev.target : null;
    if (t && (t.closest('.gap-chip') || t.closest('#gapPopover'))) {
      if (t.closest('#gapPopover [data-action]')) closeGap(); // (its button opens a dialog)
      return;
    }
    closeGap();
  });
  window.addEventListener('resize', () => closeGap());
  window.addEventListener('scroll', (ev) => {
    const t = ev.target;
    if (!anchor || !(t === document || (t instanceof Node && t.contains(anchor)))) return;
    const r = anchor.getBoundingClientRect();
    if (!anchor.isConnected || r.bottom < 0 || r.top > window.innerHeight) closeGap();
    else placeNear(ensurePop(), anchor, 340);
  }, true);
}

registerActions('click', { showGap: (el) => showGap(el) });
