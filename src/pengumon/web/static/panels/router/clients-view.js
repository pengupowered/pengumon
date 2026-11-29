// What the Local network modal's parts share (clients.js and its siblings): the one `view` state, the ranges on offer, the
// device the lists come from, and the small element builders. Nothing here draws or asks the server.

import { rangeOptions, retentionDays } from '../../js/ranges.js';
import { clientsDevice } from './topology.js';

// The ranges on offer: 1 h up to what the router's client counts are kept for (js/ranges.js)
export const options = () => rangeOptions({ days: retentionDays('router'), min: '1h' });

export const view = {
  data: null, // the last /clients answer
  history: null, // the last /clients/history answer
  since: null, // where All starts when that is the oldest stored count (not the retention's start), else null
  sortKey: 'label',
  sortDir: 1,
  showOffline: false,
  filter: null, // null, or { kind: 'node' | 'band', value } or { kind: 'new' }: what the table is narrowed to
  open: null, // the inline form that is open: { key, kind: 'mark' | 'forget', draft }; one at a time, kept over a refresh
  flash: null, // the key of the row to flash once after a Mark as known or Forget
  refocus: null, // what to focus after the next drawing: { key, form } (the form's first control) or { key } (the row's button)
  rangeSeconds: 86400,
  chartMode: 'band',
  chart: null,
  timer: null
};

export const deviceUrl = () => `/api/devices/${encodeURIComponent(clientsDevice().id)}`;

export function make(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined && text !== null) el.textContent = text;
  if (className) el.className = className;
  return el;
}

export function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'i sm');
  svg.setAttribute('aria-hidden', 'true');
  const use = svg.appendChild(document.createElementNS('http://www.w3.org/2000/svg', 'use'));
  use.setAttribute('href', `#i-${name}`);
  return svg;
}

export function nodeLabel(id) {
  const node = view.data && view.data.nodes.find(n => n.id === id);
  return node ? node.label : (id || '-');
}

// The table's columns now: the six of the clients (five without mesh nodes), and two more when the server tracks new devices.
export const columns = (data = view.data, hasNodes = !!data && data.nodes.length > 0) => 5 + (hasNodes ? 1 : 0) + (data && data.new_devices ? 2 : 0);

export const isFilter = (kind, value) => !!view.filter && view.filter.kind === kind && view.filter.value === value;
