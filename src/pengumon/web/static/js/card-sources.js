// Which devices feed each card (owner's choice, 2026-11-18, "header chips"): a chip in the card's header per device, from
// the card's declared parts (panel.json `uses`, served as <body data-sources> by web/ui.py) and the devices this browser
// sees (state.devices: a preview's too). A solid chip: the card needs that device (its whole-card part: without it the card
// is not on the dashboard). A dashed "+" chip: the device adds a part, and the card works without it. No chip for what
// Pengumon measures itself (the probes, the speed tests), nor for a device's own card (the Router card of the router, the
// Cable modem card of the modem: its title says it). A chip opens what that device feeds on the card, in plain words, with
// Preview without it (js/device-preview.js, this browser only).

import { state } from './state.js';
import { primaryDevice } from './devices.js';
import { registerActions } from './dispatch.js';
import { escapeHtml } from './escape.js';
import { placeNear } from './help.js';
import { currentPreview, startPreview } from './device-preview.js';

// What each capability reads from a device, said for any device that offers it (never one vendor's names).
const FROM = {
  wan_counters: 'its internet byte counters',
  router_system: 'its status: CPU, memory, uptime',
  client_inventory: 'its list of connected devices',
  mesh: 'its mesh nodes',
  traffic_usage: 'its traffic per device, hour and app',
  access_line: 'its line readings: signal, errors, channels'
};

let declared = null;
function declarations() {
  if (declared === null) {
    try { declared = JSON.parse(document.body.dataset.sources || '{}') || {}; } catch (e) { declared = {}; }
  }
  return declared;
}

// The devices one card's parts come from, in the order its parts name them: [{device, needed, parts: [{label, needed,
// from: [...]}]}]. `uses`: the card's declared parts ({label, capabilities, needed}); `own`: the card's own device (a card
// per device: the Router and Cable modem cards), whose capabilities are its own and get no chip. Another capability comes
// from the device the single-device views use for it (devices.js primaryDevice); one no device offers is left out (its
// part is not shown either).
function cardSources(uses, own = null, devices = state.devices) {
  const ownDevice = own ? devices.find((d) => d.id === own) || null : null;
  const out = new Map();
  (uses || []).forEach((use) => {
    use.capabilities.forEach((cap) => {
      if (ownDevice && ownDevice.offers.includes(cap)) return;
      const device = primaryDevice(cap);
      if (!device || (ownDevice && device.id === ownDevice.id)) return;
      const entry = out.get(device.id) || { device, needed: false, parts: [] };
      entry.needed = entry.needed || !!use.needed;
      let part = entry.parts.find((p) => p.label === use.label);
      if (!part) {
        part = { label: use.label, needed: !!use.needed, from: [] };
        entry.parts.push(part);
      }
      if (FROM[cap] && !part.from.includes(FROM[cap])) part.from.push(FROM[cap]);
      out.set(device.id, entry);
    });
  });
  return [...out.values()];
}

// What a chip calls a device: what it is ("Example router"), or with its model when two devices are the same kind.
function deviceWords(device, devices = state.devices) {
  const kind = device.kind || device.driver || device.id;
  return devices.filter((d) => (d.kind || d.driver) === kind).length > 1 ? (device.label || `${kind} · ${device.id}`) : kind;
}

const iconOf = (device) => (device.offers.includes('access_line') ? 'modem' : 'router');

function chip(panelId, entry) {
  const words = deviceWords(entry.device);
  const b = document.createElement('button');
  b.type = 'button';
  b.className = `src-chip${entry.needed ? '' : ' adds'}`;
  b.dataset.action = 'showCardSource';
  b.dataset.arg = panelId;
  b.dataset.arg2 = entry.device.id;
  b.dataset.device = entry.device.id;
  b.setAttribute('aria-haspopup', 'dialog');
  b.setAttribute('aria-expanded', 'false');
  b.title = entry.needed ? `This card needs the ${words}` : `The ${words} adds to this card; it works without it`;
  b.innerHTML = `${entry.needed ? '' : '<span class="src-plus" aria-hidden="true">+</span>'}<svg class="i sm" aria-hidden="true"><use href="#i-${iconOf(entry.device)}"/></svg><span>${escapeHtml(words)}</span>`;
  return b;
}

// The chips of every card on the page (after the layout mounted them). A card that is drawn again keeps its header.
function paintCardSources(root = document) {
  const all = declarations();
  root.querySelectorAll('[data-panel]').forEach((section) => {
    const uses = all[section.dataset.panel];
    if (!uses) return;
    section.querySelectorAll(':scope > .panel').forEach((card) => {
      const head = card.querySelector(':scope > .panel-h');
      if (!head) return;
      head.querySelector(':scope > .src-chips')?.remove();
      const entries = cardSources(uses, card.dataset.device || null);
      if (!entries.length) return;
      const box = document.createElement('span');
      box.className = 'src-chips';
      entries.forEach((e) => box.appendChild(chip(section.dataset.panel, e)));
      const tools = head.querySelector(':scope > .panel-tools');
      head.insertBefore(box, tools || null);
    });
  });
}

// --- the popover a chip opens ----------------------------------------------------------------------------------------

let pop = null;
let anchor = null;

function ensurePop() {
  if (pop) return pop;
  pop = document.createElement('div');
  pop.id = 'cardSourcePopover';
  pop.className = 'src-pop';
  pop.setAttribute('role', 'dialog');
  pop.hidden = true;
  document.body.appendChild(pop);
  return pop;
}

function closeSource(focusBack = false) {
  if (anchor) {
    anchor.setAttribute('aria-expanded', 'false');
    if (focusBack) anchor.focus();
    anchor = null;
  }
  if (pop) pop.hidden = true;
}

function showSource(button) {
  if (anchor === button) {
    closeSource();
    return;
  }
  const panelId = button.dataset.arg;
  const card = button.closest('.panel');
  const entry = cardSources(declarations()[panelId], card ? card.dataset.device || null : null)
    .find((e) => e.device.id === button.dataset.arg2);
  if (!entry) return;
  closeSource();
  const words = deviceWords(entry.device);
  const p = ensurePop();
  p.setAttribute('aria-label', `The ${words} on this card`);
  p.innerHTML = `<b class="src-pop-t">The ${escapeHtml(words)} on this card</b>
    <p class="src-pop-lead">${entry.needed ? 'This card needs it: without it the card is not on the dashboard.' : 'It adds these parts; without it the card works and they are left out.'}</p>
    <ul class="src-pop-parts">${entry.parts.map((part) => `<li><span class="src-pop-part">${escapeHtml(part.label)}</span><span class="src-pop-kind">${part.needed ? 'needed' : 'adds'}</span><span class="src-pop-from">from ${escapeHtml(part.from.join(', '))}</span></li>`).join('')}</ul>
    <p class="src-pop-acts"><button type="button" class="btn sm outline" data-action="previewWithoutDevice" data-arg="${escapeHtml(entry.device.id)}">Preview without the ${escapeHtml(words)}</button></p>`;
  p.hidden = false;
  anchor = button;
  button.setAttribute('aria-expanded', 'true');
  placeNear(p, button, 360);
}

// This browser's preview with the device left out (the other devices' choices kept), as Settings > Display starts it.
function previewWithout(deviceId) {
  const modes = { ...currentPreview(), [deviceId]: 'absent' };
  const names = {};
  (state.configuredDevices || state.devices).forEach((d) => { if (d.id in modes) names[d.id] = deviceWords(d); });
  startPreview(modes, names);
}

export function initCardSources() {
  paintCardSources();
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && anchor) closeSource(true); });
  document.addEventListener('click', (ev) => {
    if (!anchor) return;
    const t = ev.target instanceof Element ? ev.target : null;
    if (t && (t.closest('.src-chip') || t.closest('#cardSourcePopover'))) return;
    closeSource();
  });
  window.addEventListener('resize', () => closeSource());
  window.addEventListener('scroll', (ev) => {
    const t = ev.target;
    if (!anchor || !(t === document || (t instanceof Node && t.contains(anchor)))) return;
    const r = anchor.getBoundingClientRect();
    if (r.bottom < 0 || r.top > window.innerHeight) closeSource();
    else placeNear(ensurePop(), anchor, 360);
  }, true);
}

registerActions('click', {
  showCardSource: (el) => showSource(el),
  previewWithoutDevice: (el) => previewWithout(el.dataset.arg)
});
