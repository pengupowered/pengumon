// The new-device parts of the Local network table: the "First / last seen" cell, the Mark as known / Forget button, the
// inline form under a row, and the note about the devices learned without alerts (the tracker's rows, clients/seen.py).
// They only build elements; opening, closing and sending the form is clients.js.

import { localFormat } from '../../js/clock.js';
import { columns, make, view } from './clients-view.js';

const SEEN_TIME = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' };

// "First / last seen" (the tracker's rows, clients/seen.py): when it was first seen, and whether it is here now.
export function seenCell(c) {
  const td = make('td', null, 'seen-s');
  td.dataset.l = 'First / last seen';
  const s = c.seen;
  if (!s || s.first_seen === null) { td.textContent = '-'; return td; }
  td.append(localFormat(s.first_seen * 1000, SEEN_TIME));
  if (s.learned) td.appendChild(make('span', ' (learned)', 'muted'));
  const last = c.online ? 'last seen now' : (s.last_seen === null ? 'not seen online yet' : `last seen ${localFormat(s.last_seen * 1000, SEEN_TIME)}`);
  td.appendChild(make('span', last, 'sub'));
  return td;
}

export function actionCell(c) {
  const td = make('td', null, 'wide act-td');
  const state = c.seen && c.seen.state;
  const button = (text, action, className) => {
    const b = td.appendChild(make('button', text, className));
    b.type = 'button';
    b.dataset.action = action;
    b.dataset.arg = c.key;
    b.setAttribute('data-needs-edit', '');
    return b;
  };
  if (state === 'new') button('Mark as known', 'openMarkKnown', 'btn sm primary');
  else if (state === 'known') button('Forget', 'openForget', 'btn sm');
  else if (state === 'forgotten') td.appendChild(make('span', 'Will alert as new when it joins again', 'gone'));
  return td;
}

// The inline form under a row: Mark as known (with a name, where names are shown) or the Forget question.
export function formRow(c, data) {
  const { kind, draft } = view.open;
  const tr = make('tr', null, 'form-row');
  const td = tr.appendChild(make('td'));
  td.colSpan = columns(data);
  const form = td.appendChild(make('form', null, 'inline-form'));
  form.dataset.arg = c.key;
  form.setAttribute('data-needs-edit', '');
  const after = `After this, ${c.label} no longer alerts when it comes back.`;
  if (kind === 'mark') {
    form.dataset.submit = 'saveMarkKnown';
    const field = form.appendChild(make('div', null, 'field'));
    if (data.privacy.applied === 'full') {
      field.appendChild(make('label', 'Name (optional)')).htmlFor = 'markKnownName';
      const input = field.appendChild(make('input', null, 'input'));
      Object.assign(input, { id: 'markKnownName', type: 'text', maxLength: 40, autocomplete: 'off', placeholder: c.label, value: draft || '' });
      field.appendChild(make('span', `Leave empty to keep "${c.label}". ${after}`, 'hint'));
    } else {
      field.appendChild(make('span', after, 'hint'));
    }
    const save = form.appendChild(make('button', 'Save', 'btn sm primary'));
    save.type = 'submit';
  } else {
    form.dataset.submit = 'confirmForget';
    const field = form.appendChild(make('div', null, 'field'));
    field.appendChild(make('b', `Forget ${c.label}?`));
    field.appendChild(make('span', 'It will alert as new next time it joins.', 'hint'));
    const go = form.appendChild(make('button', 'Forget', 'btn sm danger'));
    go.type = 'submit';
  }
  const cancel = form.appendChild(make('button', 'Cancel', 'btn sm'));
  cancel.type = 'button';
  cancel.dataset.action = 'cancelClientForm';
  form.appendChild(make('p', null, 'fine')).hidden = true; // the server's reason, when it refuses
  form.addEventListener('keydown', (ev) => { // Escape leaves the form, not the window (modal.js listens on the document)
    if (ev.key !== 'Escape') return;
    ev.stopPropagation();
    ev.preventDefault();
    cancel.click(); // the Cancel action closes the form (clients.js)
  });
  return tr;
}

// "60 devices the router knew on 23 Nov (36 online, 24 offline that it remembered) were learned without alerts": for 30 days
// after the router's first list. The router's list holds offline devices it remembers too, which the table hides until
// "Show offline" is ticked, so the note says how many were which (a baseline stored before 1.0 has no online count).
function baselineText(b, date) {
  const single = b.count === 1;
  let which;
  if (typeof b.online !== 'number') which = 'online or remembered';
  else if (b.online >= b.count) which = single ? 'online' : 'all online';
  else if (b.online <= 0) which = single ? 'offline, remembered by the router' : 'all offline, remembered by the router';
  else which = `${b.online} online, ${b.count - b.online} offline that it remembered`;
  return `${b.count} ${single ? 'device' : 'devices'} the router knew on ${date} (${which}) ${single ? 'was' : 'were'} learned without alerts.`;
}

export function renderBaselineNote(data) {
  const box = document.getElementById('clientsBaselineNote');
  const b = data.new_devices && data.new_devices.baseline;
  const show = !!b && b.count > 0 && Date.now() / 1000 - b.at < 30 * 86400;
  box.hidden = !show;
  if (!show) return;
  box.querySelector('span').textContent = baselineText(b, localFormat(b.at * 1000, { day: 'numeric', month: 'short' }));
}
