// Write-only secret slots (ntfy topic and token, a webhook's URL, a header's value). The server never sends a value, only
// {set, source, host, held}; the page can replace a slot (a password box whose text goes into the draft) or remove it.
// After a Save the box is empty again and the row shows "Set · host". A header secret or the ntfy token set where
// Pengumon is started (the environment, a secret file) cannot be changed here; when it is `held` (not sent to a new
// webhook, URL or server) the row offers Confirm: typing the same value sends it there (the server checks it).
// A box being typed in stays open through any redraw of the page (a late answer after a Save, a list drawn again): what
// was typed goes back into it (fillOpenBoxes), so the rest of the keystrokes never land outside it (review 5, R4).

import { registerActions } from '../../js/dispatch.js';
import { escapeHtml } from '../../js/escape.js';
import { S, setSecret } from './store.js';

const editing = new Set(); // slots whose password box is open

export const slotState = (slot) => (S.server && S.server.secrets[slot]) || { set: false };

export function resetEditing() { editing.clear(); }

// The slot's current state in words: "Set · ntfy.example.com", "Not set", "From environment · VAR", or the pending change.
function stateText(slot, spec) {
  const st = slotState(slot);
  if (slot in S.draft.secrets) return S.draft.secrets[slot] === '' ? 'Will be removed (unsaved)' : 'New value entered (unsaved)';
  if (st.held) return `${st.source === 'env' ? 'From environment' : 'From a secret file'} · not sent here yet`;
  if (st.source === 'env') return `From environment${spec && spec.env ? ` · ${spec.env}` : ''}`;
  if (!st.set) return 'Not set';
  return `Set${st.host ? ` · ${st.host}` : ''}`;
}

// Under a header secret's box: the webhooks it goes to now, and where a value typed in this box will go.
function sentToHtml(slot, st, pending) {
  const names = st.sent_to || [];
  const now = names.length ? `Sent to: ${names.map(escapeHtml).join(', ')}.` : (st.set ? 'Sent to no webhook yet.' : '');
  const typed = pending && S.draft.secrets[slot] !== '' ? ' Typed here, it goes to this webhook (and keeps the others only if it is the same value).' : '';
  return now || typed ? `<p class="fine" data-sent-to>${now}${typed}</p>` : '';
}

// The inside of a slot box. `spec` is the schema's secret entry (label, kind, env) or a small stand-in for a header.
function slotInner(slot, spec) {
  const st = slotState(slot);
  const env = st.source === 'env' || st.source === 'secret_file';
  const pending = slot in S.draft.secrets;
  const label = escapeHtml(spec.label);
  const slotAttr = escapeHtml(slot);
  const confirmable = env && st.held; // typed the same, it goes where the settings point it
  const open = editing.has(slot) && (!env || confirmable); // the password box is up: it has its own Cancel
  const buttons = open ? '' : pending
    ? `<button type="button" class="btn sm" data-action="settingsSecretUndo" data-slot="${slotAttr}" data-needs-edit>Undo</button>`
    : confirmable ? `<button type="button" class="btn sm" data-action="settingsSecretReplace" data-slot="${slotAttr}" data-needs-edit>Confirm</button>`
    : env ? '' : `<button type="button" class="btn sm" data-action="settingsSecretReplace" data-slot="${slotAttr}" data-needs-edit>${st.set ? 'Replace' : 'Set'}</button>`
      + (st.set ? `<button type="button" class="btn sm danger" data-action="settingsSecretRemove" data-slot="${slotAttr}" data-needs-edit>Remove</button>` : '');
  const where = st.last_used
    ? `It was last sent to <code>${escapeHtml(st.last_used)}</code>: check that this webhook or server is really yours before you type it.`
    : 'Pengumon has no record of where it was sent before: check that this webhook or server is really yours before you type it.';
  const hint = (confirmable && !pending ? `<p class="fine set-confirm-hint">It is only sent where it was used before. ${where} To send it here too, type the same value: Pengumon checks it at Save, and keeps it where it is set.</p>` : '')
    + (slot.startsWith('webhook_header.') ? sentToHtml(slot, st, pending) : '');
  const box = open
    ? `<div class="set-secret-edit"><input class="input mono" type="password" autocomplete="new-password" spellcheck="false" data-input="settingsSecretInput" data-slot="${slotAttr}" aria-label="New value of ${label}"${spec.kind === 'url' ? ' placeholder="https://…"' : ''}>
        <button type="button" class="btn sm" data-action="settingsSecretCancel" data-slot="${slotAttr}">Cancel</button></div>` : '';
  return `<div class="set-main"><span class="set-label">${label}</span>
      <div class="set-input set-secret-state"><span class="chip${env ? ' st st-unknown' : ''}" data-state>${escapeHtml(stateText(slot, spec))}</span>${buttons}</div></div>
    ${hint}${box}<p class="set-msg" data-msg role="alert">${escapeHtml(S.errors[`secrets.${slot}`] || '')}</p>`;
}

export function slotHtml(slot, spec) {
  return `<div class="set-row set-slot" data-slot="${escapeHtml(slot)}">${slotInner(slot, spec)}</div>`;
}

// Specs the boxes were built with, by slot (the dialog registers them as it renders).
const specs = new Map();
export function rememberSlot(slot, spec) { specs.set(slot, spec); }

function redraw(slot) {
  document.querySelectorAll(`.set-slot[data-slot="${CSS.escape(slot)}"]`).forEach((box) => {
    box.innerHTML = slotInner(slot, specs.get(slot) || { label: slot, kind: 'token' });
    fillOpenBoxes(box);
    const input = box.querySelector('input');
    if (input) input.focus();
  });
}

export function refreshSlots() {
  document.querySelectorAll('.set-slot[data-slot]').forEach((box) => {
    const slot = box.dataset.slot;
    if (box.querySelector('input') && document.activeElement === box.querySelector('input')) return; // being typed in
    box.innerHTML = slotInner(slot, specs.get(slot) || { label: slot, kind: 'token' });
    fillOpenBoxes(box);
  });
}

// The open boxes under `root` get back what was typed in them (it lives in the draft only, never in the markup).
export function fillOpenBoxes(root = document) {
  root.querySelectorAll('input[data-input=settingsSecretInput]').forEach((input) => {
    const text = S.draft.secrets[input.dataset.slot];
    if (typeof text === 'string' && text !== '' && input.value !== text) input.value = text;
  });
}

// The secret box that has the focus (its slot and caret), to put it back after a redraw of the page.
export function focusedBox() {
  const el = document.activeElement;
  if (!(el instanceof HTMLInputElement) || el.dataset.input !== 'settingsSecretInput') return null;
  return { slot: el.dataset.slot, start: el.selectionStart, end: el.selectionEnd };
}

export function refocusBox(at) {
  if (!at) return;
  const input = document.querySelector(`.set-slot[data-slot="${CSS.escape(at.slot)}"] input[data-input=settingsSecretInput]`);
  if (!input) return;
  input.focus();
  try { input.setSelectionRange(at.start, at.end); } catch (e) { /* a type without a caret */ }
}

registerActions('click', {
  settingsSecretReplace: (el) => openBox(el.dataset.slot),
  settingsSecretCancel: (el) => dropPending(el.dataset.slot),
  settingsSecretRemove: (el) => removeSlot(el.dataset.slot),
  settingsSecretUndo: (el) => dropPending(el.dataset.slot)
});

function openBox(slot) {
  editing.add(slot);
  redraw(slot);
}

function dropPending(slot) {
  editing.delete(slot);
  setSecret(slot, undefined);
  redraw(slot);
}

function removeSlot(slot) {
  editing.delete(slot);
  setSecret(slot, '');
  redraw(slot);
}

// Typing in a slot's box: the text goes into the draft (kept in memory only; it is not shown anywhere else).
registerActions('input', { settingsSecretInput: (el) => secretInput(el) });

function secretInput(el) {
  const slot = el.dataset.slot;
  const text = el.value;
  // a header's box belongs to one webhook (its card): the secret goes to that one only
  const card = slot.startsWith('webhook_header.') ? el.closest('.set-card[data-id]') : null;
  if (text === '') setSecret(slot, undefined); else setSecret(slot, text, card ? card.dataset.id : undefined);
  const state = el.closest('.set-slot').querySelector('[data-state]');
  if (state) state.textContent = text === '' ? stateText(slot, specs.get(slot)) : 'New value entered (unsaved)';
}
