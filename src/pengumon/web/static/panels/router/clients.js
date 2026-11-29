// The Local network modal: the topology at the top (topology.js, fed with the answers loaded here) and, when the
// `clients` feature is available (devices.js), the devices connected to the network (from /api/devices/{id}/clients), a
// table to sort and filter, and the number of clients over time (/api/devices/{id}/clients/history). Refreshes every
// minute while open; nothing goes through the websocket.
//
// What the server hides (names, IP and MAC addresses under privacy.client_details) is simply absent from the rows. Every
// value is shown through textContent. The Wi-Fi link rate is not traffic and is labeled so.
//
// This file is the window's life: opening it, the refresh timer, loading, the actions of its markup and the Mark as known /
// Forget forms. The pieces: clients-view.js (the shared state), clients-api.js (the requests), clients-table.js and
// clients-new.js (the table and its new-device parts), clients-chart.js (the chart).


import { registerActions } from '../../js/dispatch.js';
import { entryIsSpent, keepKeyboard, openModal } from '../../js/modal.js';
import { fillRangeSelect, loadFromOldest } from '../../js/ranges.js';
import { clientsDevice, setTopologyClients, setTopologyFilter } from './topology.js';
import { fetchClients, fetchClientsHistory, sendKnown } from './clients-api.js';
import { clearChart, renderChart } from './clients-chart.js';
import { renderClients } from './clients-table.js';
import { columns, isFilter, make, options, view } from './clients-view.js';

const REFRESH_MS = 60000;

const modal = () => document.getElementById('networkModal');

// Opens the modal; `nodeId` (optional) filters the client table to one mesh node; `options` go to openModal (the alert's link).
function openNetworkModal(nodeId, options) {
  const lists = !!clientsDevice();
  document.querySelectorAll('#networkModal .clients-only').forEach((el) => { el.hidden = !lists; });
  document.getElementById('clientsEmpty').hidden = lists;
  document.getElementById('clientsUpdated').textContent = '';
  markRange();
  keepKeyboard(document.getElementById('networkModal'));
  openModal('networkModal', options);
  if (nodeId !== undefined) view.filter = nodeId ? { kind: 'node', value: nodeId } : null;
  setTopologyClients(view.data);
  setTopologyFilter(view.filter && view.filter.kind === 'node' ? view.filter.value : null);
  if (!clientsDevice()) return;
  loadClients();
  loadHistory();
  clearInterval(view.timer);
  view.timer = setInterval(() => {
    if (!modal().classList.contains('active')) {
      clearInterval(view.timer);
      view.timer = null;
      return;
    }
    loadClients();
    loadHistory();
  }, REFRESH_MS);
}

let clientsSeq = 0; // the newest request of each kind wins: an older answer that lands later is dropped
let historySeq = 0;

async function loadClients() {
  const mine = ++clientsSeq;
  try {
    const data = await fetchClients();
    if (mine !== clientsSeq) return;
    view.data = data;
    setTopologyClients(view.data);
    renderClients();
  } catch (e) {
    if (mine !== clientsSeq) return;
    const body = document.getElementById('clientsBody');
    body.replaceChildren();
    const td = make('td', `Could not load the clients: ${e.message}`, 'clients-empty');
    td.colSpan = columns();
    body.appendChild(make('tr')).appendChild(td);
  }
}

async function loadHistory() {
  const mine = ++historySeq;
  const end = Math.floor(Date.now() / 1000);
  try {
    const all = !!options().find((o) => o.seconds === view.rangeSeconds && o.all);
    // All starts at the oldest stored count when that is younger than the retention (js/ranges.js)
    const { answer: history, since } = await loadFromOldest({
      all, kind: 'router', start: end - view.rangeSeconds, end, ask: fetchClientsHistory, current: () => mine === historySeq,
      widthOf: (h) => h.bucket_seconds, oldest: (h) => (h.points.length ? h.points[0].ts : null)
    });
    if (mine !== historySeq) return;
    view.history = history;
    view.since = since;
    renderChart();
  } catch (e) {
    if (mine !== historySeq) return;
    clearChart(`Could not load the history: ${e.message}`);
  }
}

function openClientForm(key, kind) {
  view.open = { key, kind, draft: '' };
  view.refocus = { key, form: true };
  renderClients();
}

function closeClientForm(key) {
  view.open = null;
  view.refocus = { key };
  renderClients();
}

// Mark as known / Forget: the server's answer closes the form; a refusal stays under the form, as the server words it.
async function sendClientForm(form, method, body) {
  const key = form.dataset.arg;
  const note = form.querySelector('p.fine');
  const buttons = form.querySelectorAll('button');
  buttons.forEach((b) => { b.disabled = true; });
  try {
    await sendKnown(key, method, body);
    view.open = null;
    view.flash = key;
    view.refocus = { key };
    await loadClients();
  } catch (e) {
    note.textContent = e.message;
    note.hidden = false;
    buttons.forEach((b) => { b.disabled = false; });
    (form.querySelector('input') ?? form.querySelector('button[type=submit]'))?.focus(); // (a disabled button lost the focus)
  }
}

function markActive(containerId, arg) {
  document.querySelectorAll(`#${containerId} button`).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.arg === String(arg))));
}

function markRange() {
  const host = document.getElementById('clientsRangeButtons');
  if (!host) return;
  const list = options();
  const hit = list.find((o) => o.seconds === view.rangeSeconds) || list.find((o) => o.id === '24h') || list[0];
  view.rangeSeconds = hit.seconds; // (a range the retention no longer keeps gives way to 24 h)
  fillRangeSelect(host, { options: list, value: hit.id, action: 'setClientsRange', label: 'Time range' });
}

function setClientsRange(seconds) {
  if (!options().some((o) => o.seconds === seconds)) return;
  view.rangeSeconds = seconds;
  markRange();
  loadHistory();
}

function setClientsChartMode(mode) {
  view.chartMode = mode;
  markActive('clientsModeButtons', mode);
  renderChart();
}

function sortClients(key) {
  view.sortDir = view.sortKey === key ? -view.sortDir : 1;
  view.sortKey = key;
  renderClients();
}

function toggleOfflineClients(checked) {
  view.showOffline = checked;
  renderClients();
}

// Sets (not toggles) the node filter; an empty id clears it (the topology's mesh nodes and lone pill).
function setClientsNodeFilter(nodeId) {
  view.filter = nodeId ? { kind: 'node', value: nodeId } : null;
  renderClients();
}

function filterClientsNode(nodeId) {
  view.filter = isFilter('node', nodeId) ? null : { kind: 'node', value: nodeId };
  renderClients();
}

function filterClientsNew() {
  view.filter = isFilter('new') ? null : { kind: 'new' };
  renderClients();
}

function filterClientsBand(band) {
  view.filter = isFilter('band', band) ? null : { kind: 'band', value: band };
  renderClients();
}

// The link in a new-device alert (#new-devices) opens this window on the New devices. A Forward onto the entry of a window
// that was closed also lands on that address, and opens nothing (the entry is spent).
let watching = false;
export function watchNewDevicesLink() {
  const open = () => {
    if (location.hash !== '#new-devices' || !clientsDevice()) return;
    if (modal().classList.contains('active')) { // the window is open already: the link switches its filter
      view.filter = { kind: 'new' };
      renderClients();
      return;
    }
    if (entryIsSpent()) return;
    view.filter = { kind: 'new' };
    openNetworkModal(undefined, { hash: '#new-devices', adopt: true });
  };
  if (!watching) window.addEventListener('hashchange', open);
  watching = true;
  open();
}

// The actions this module's markup names (see dispatch.js).
registerActions('click', {
  openNetworkModal: () => openNetworkModal(),
  openNetworkModalAt: (el) => openNetworkModal(el.dataset.arg),
  setClientsNodeFilter: (el) => setClientsNodeFilter(el.dataset.arg),
  sortClients: (el) => sortClients(el.dataset.arg),
  filterClientsNode: (el) => filterClientsNode(el.dataset.arg),
  filterClientsBand: (el) => filterClientsBand(el.dataset.arg),
  filterClientsNew: () => filterClientsNew(),
  openMarkKnown: (el) => openClientForm(el.dataset.arg, 'mark'),
  openForget: (el) => openClientForm(el.dataset.arg, 'forget'),
  cancelClientForm: (el) => closeClientForm(el.closest('form').dataset.arg),
  clearClientsFilter: () => setClientsNodeFilter(''),
  setClientsChartMode: (el) => setClientsChartMode(el.dataset.arg)
});
registerActions('submit', {
  saveMarkKnown: (form, ev) => {
    ev.preventDefault();
    const input = form.querySelector('input');
    const body = { name: input ? input.value.trim() : '' };
    sendClientForm(form, 'POST', body);
  },
  confirmForget: (form, ev) => {
    ev.preventDefault();
    sendClientForm(form, 'DELETE', null);
  }
});
registerActions('change', {
  setClientsRange: (el) => { const hit = options().find((o) => o.id === el.value); if (hit) setClientsRange(hit.seconds); },
  toggleOfflineClients: (el) => toggleOfflineClients(el.checked)
});

