// The Local network table: the filter chips, the sort, the rows and the redraw that keeps what was typed in an open form,
// the focus and the caret. It draws `view.data` (clients.js loads it).

import { CLIENT_KINDS, deviceName } from '../../js/device-text.js';
import { localFormat } from '../../js/clock.js';
import { formatDuration } from '../../js/format.js';
import { levelOfGrade } from '../../js/grades.js';
import { clientsDevice, setTopologyFilter } from './topology.js';
import { actionCell, formRow, renderBaselineNote, seenCell } from './clients-new.js';
import { columns, icon, isFilter, make, nodeLabel, view } from './clients-view.js';

function chip(text, action, arg, active) {
  const el = make(action ? 'button' : 'span', text, 'chip clients-chip');
  if (action) {
    el.type = 'button';
    el.setAttribute('aria-pressed', String(!!active));
    el.dataset.action = action;
    el.dataset.arg = arg;
  }
  return el;
}

function renderChips(data) {
  const chips = document.getElementById('clientsChips');
  chips.replaceChildren();
  const s = data.summary;
  chips.appendChild(chip(`${s.online} online`, 'clearClientsFilter', '', !view.filter));
  if (data.new_devices) chips.appendChild(chip(`New (${data.new_devices.new})`, 'filterClientsNew', '', isFilter('new')));
  chips.appendChild(chip(`${s.wired} wired`, 'filterClientsBand', 'wired', isFilter('band', 'wired')));
  Object.keys(s.by_band).sort().forEach(band => chips.appendChild(chip(`${s.by_band[band]} on ${band}`, 'filterClientsBand', band, isFilter('band', band))));
  data.nodes.forEach(node => {
    const n = s.by_node[node.id] || 0;
    chips.appendChild(chip(`${node.label}: ${n}`, 'filterClientsNode', node.id, isFilter('node', node.id)));
  });
}

const bandOf = (c) => (c.connection === 'wired' ? 'wired' : c.band);

function visibleClients(data) {
  const f = view.filter;
  const fits = (c) => (f.kind === 'new' ? !!c.seen && c.seen.state === 'new' : f.kind === 'node' ? c.node === f.value : bandOf(c) === f.value);
  // the New filter lists offline New devices too: its chip counts them, and a device that joined and left is the one to mark
  return data.clients.filter(c => (view.showOffline || c.online || (!!f && f.kind === 'new')) && (!f || fits(c)));
}

function sortValue(c, key) {
  if (key === 'connection') return c.connection === 'wired' ? 'wired' : `wifi ${c.band || ''}`;
  if (key === 'node') return c.node ? nodeLabel(c.node).toLowerCase() : null;
  const v = c[key];
  return typeof v === 'string' ? v.toLowerCase() : v;
}

function sorted(list) {
  const key = view.sortKey;
  return list.slice().sort((a, b) => {
    const x = sortValue(a, key);
    const y = sortValue(b, key);
    if ((x === null || x === undefined) !== (y === null || y === undefined)) return x === null || x === undefined ? 1 : -1;
    if (x === y || x === null || x === undefined) return 0;
    return (x < y ? -1 : 1) * view.sortDir;
  });
}

function row(c, hasNodes, data) {
  const tr = make('tr', null, [c.online ? '' : 'offline', c.seen && c.seen.state === 'new' ? 'is-new' : '', view.flash === c.key ? 'flash' : ''].filter(Boolean).join(' '));
  tr.dataset.key = c.key;
  const name = tr.appendChild(make('td', null, 'lead'));
  const who = name.appendChild(make('span', null, 'cl-name'));
  const kind = CLIENT_KINDS[c.kind]; // [label, icon] for a device type the router knows, else the connection's icon
  who.appendChild(icon(kind ? kind[1] : (c.connection === 'wired' ? 'plug' : 'host')));
  const text = who.appendChild(make('span'));
  const primary = text.appendChild(make('span', null, 'primary'));
  primary.appendChild(make('span', c.label, 'cl-label'));
  if (c.seen && c.seen.state === 'new') primary.appendChild(make('span', 'New', 'nbadge'));
  if (c.seen && c.seen.private_address) {
    const tag = primary.appendChild(make('span', null, 'ptag'));
    tag.title = 'A phone\'s private Wi-Fi address';
    tag.append(icon('lock'), 'private address');
  }
  if (c.seen && c.seen.state === 'forgotten') primary.appendChild(make('span', 'Forgotten', 'chip'));
  const detail = [kind ? kind[0] : null, c.ip, c.mac].filter(Boolean).join(' · ');
  if (detail) text.appendChild(make('span', detail, 'sub mono'));
  if (c.traffic_hint) { // the app the router counted at least 80 % of its last 24 hours as (Internet use has the figures)
    const hint = text.appendChild(make('span', `mostly ${c.traffic_hint}`, 'sub cl-hint'));
    hint.title = 'The router counted at least 80 % of this device\'s last 24 hours of traffic as this app';
  }
  const conn = tr.appendChild(make('td', null, 'aside')).appendChild(make('span', null, 'chip'));
  conn.appendChild(icon(c.connection === 'wired' ? 'plug' : 'wifi'));
  conn.append(c.connection === 'wired' ? 'Wired' : (c.band || 'Wi-Fi'));
  if (hasNodes) tr.appendChild(make('td', c.node ? nodeLabel(c.node) : '-')).dataset.l = 'Node';
  const signal = tr.appendChild(make('td'));
  signal.dataset.l = '';
  if (c.signal) {
    const s = c.signal; // word, bars and grade come from the server (grades.py signal_grade)
    const sig = signal.appendChild(make('span', null, `sig st-${levelOfGrade(s.grade)}`));
    const bars = sig.appendChild(make('span', null, 'bars'));
    for (let b = 1; b <= 4; b++) bars.appendChild(make('i', null, b <= s.bars ? 'on' : ''));
    sig.append(s.word, ' ');
    sig.appendChild(make('span', `${c.rssi_dbm} dBm`, 'w num'));
  } else {
    signal.appendChild(make('span', c.connection === 'wired' ? 'wired' : '-', 'muted'));
  }
  const speed = tr.appendChild(make('td', c.link_tx_mbps === null || c.link_tx_mbps === undefined
    ? '-' : `${Math.round(c.link_tx_mbps)} / ${Math.round(c.link_rx_mbps ?? 0)} Mbps`, 'num'));
  speed.dataset.l = 'Link';
  tr.appendChild(make('td', formatDuration(c.connected_s), 'num')).dataset.l = 'Connected';
  if (data.new_devices) {
    tr.appendChild(seenCell(c));
    tr.appendChild(actionCell(c));
  }
  return tr;
}

export function renderClients() {
  const data = view.data;
  if (!data) return;
  const hasNodes = data.nodes.length > 0;
  if (view.filter && view.filter.kind === 'node' && !data.nodes.some(n => n.id === view.filter.value)) view.filter = null;
  setTopologyFilter(view.filter && view.filter.kind === 'node' ? view.filter.value : null);

  const owner = clientsDevice();
  const asOf = data.ts ? `as of ${localFormat(data.ts * 1000, { hour: '2-digit', minute: '2-digit' })}` : 'waiting for the first client list';
  document.getElementById('clientsUpdated').textContent = [owner ? deviceName(owner) : null, asOf].filter(Boolean).join(' · ');
  if (view.filter && view.filter.kind === 'new' && !data.new_devices) view.filter = null;
  const note = document.getElementById('clientsPrivacyNote');
  note.hidden = !data.privacy.hint;
  note.textContent = data.privacy.hint || '';
  renderChips(data);

  document.getElementById('clientsNodeHead').style.display = hasNodes ? '' : 'none';
  document.getElementById('clientsNodeModeBtn').style.display = hasNodes ? '' : 'none';
  const filter = document.getElementById('clientsNodeFilter');
  filter.textContent = view.filter
    ? `Showing only ${view.filter.kind === 'new' ? 'New devices' : view.filter.kind === 'node' ? nodeLabel(view.filter.value) : (view.filter.value === 'wired' ? 'wired devices' : view.filter.value)} (press its chip again, or "online", to clear)` : '';
  document.querySelectorAll('#networkModal .seen-only').forEach((el) => { el.hidden = !data.new_devices; });
  renderBaselineNote(data);
  document.querySelectorAll('.clients-sort').forEach(b => {
    const sorted = b.dataset.arg === view.sortKey;
    b.classList.toggle('sorted', sorted);
    const th = b.closest('th');
    if (sorted) th.setAttribute('aria-sort', view.sortDir > 0 ? 'ascending' : 'descending'); else th.removeAttribute('aria-sort');
    b.querySelector('svg')?.remove();
    if (sorted) b.appendChild(icon(view.sortDir > 0 ? 'up' : 'down'));
  });

  const body = document.getElementById('clientsBody');
  const typed = body.querySelector('.form-row input'); // what was typed in the open form survives the redraw
  if (typed && view.open) view.open.draft = typed.value;
  const active = document.activeElement; // ... and so do the focus and the caret
  const focused = view.open && !view.refocus && active && body.contains(active) ? active.closest('.form-row') : null;
  if (focused) {
    const controls = [...focused.querySelectorAll('input, button')];
    view.refocus = { key: view.open.key, form: true, index: Math.max(0, controls.indexOf(active)),
      caret: active.tagName === 'INPUT' ? [active.selectionStart, active.selectionEnd] : null };
  }
  body.replaceChildren();
  const list = sorted(visibleClients(data));
  if (!list.length) {
    const td = make('td', data.ts ? 'No devices to show.' : 'No client list yet.', 'clients-empty');
    td.colSpan = columns(data, hasNodes);
    body.appendChild(make('tr')).appendChild(td);
  }
  if (view.open && !list.some((c) => c.key === view.open.key)) view.open = null; // the device is gone (or filtered away)
  list.forEach(c => {
    body.appendChild(row(c, hasNodes, data));
    if (view.open && view.open.key === c.key) body.appendChild(formRow(c, data));
  });
  view.flash = null;
  if (view.refocus) {
    const { key, form, index, caret } = view.refocus;
    view.refocus = null;
    const tr = body.querySelector(`tr[data-key="${CSS.escape(key)}"]`);
    let target = null;
    if (form) {
      target = [...(body.querySelector('.form-row')?.querySelectorAll('input, button') ?? [])][index ?? 0] ?? null;
    } else if (tr) { // the row's button, or (after Forget there is none) the row itself: focus never falls to the page
      target = tr.querySelector('button[data-arg]') ?? tr;
      if (target === tr) tr.tabIndex = -1;
    }
    if (target) target.focus();
    if (target && caret && target.setSelectionRange) target.setSelectionRange(caret[0], caret[1]);
  }
}
