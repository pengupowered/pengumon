// Save: PUT /api/settings with the draft, and what follows (the notes, the page redrawn from the server's state, the
// settings values and themes refreshed) or, on a 409, the parts that changed elsewhere. While a password is in force, a
// change that moves a device with a password or adds or re-points an alert destination needs the current one: the
// server answers 403 at "current_password", and a small bar above the footer asks for it (askCurrent); Save sends what
// is typed there. What is typed lives in that input only, and is cleared after a save and when the dialog closes. The
// same bar asks for it when wrong tries of someone else have locked a secret's confirmation (429 at "current_password":
// with a password set, the current one lets the right value through; review 6, N4).

import { bus } from '../../js/bus.js';
import { registerActions } from '../../js/dispatch.js';
import { toast, fetchNetworkInfo } from '../../js/chrome.js';
import { escapeHtml } from '../../js/escape.js';
import { refreshSettingsValues } from '../../js/settings-values.js';
import { refreshThemes } from '../../js/themes.js';
import { detailText, request } from '../../js/api.js';
import { conflictNames } from './problems.js';
import { S, changed, clearDraft, draftTargets, dropConflicts, hasProblems, changeCount, setSecret } from './store.js';
import { stopPreview } from './preview.js';
import { focusViewersPassword, viewersPassword } from './access.js';
import { fetchVersions } from './versions.js';
import { fetchState, gotoSection, renderAll, syncAccess, updateChrome } from './render.js';
import { addNote, setNotes, showServerErrors } from './validation.js';
import { loweredKinds, lowerText } from './storage.js';
import { askConfirm } from './confirm.js';
import { renderVersions } from './transfer.js';
import { $, U, isOpen } from './ui.js';

const sentence = (names) => names.map((n) => (S.spec[n] ? `${S.spec[n].group ? `${S.spec[n].group}: ` : ''}${S.spec[n].label}` : n)).join(', ');

let confirmedLowering = false; // the question about deleted data was answered yes: the Save it asked about goes on

// The bar that asks for the current password, with the server's sentence.
function askCurrent(text) {
  $('settingsCurrentText').textContent = text;
  $('settingsCurrent').hidden = false;
  $('settingsCurrentPw').select();
  $('settingsCurrentPw').focus();
}

export function hideCurrentPrompt() {
  const bar = $('settingsCurrent');
  if (!bar) return;
  bar.hidden = true;
  $('settingsCurrentPw').value = '';
}

registerActions('submit', { settingsCurrentSave: (el, ev) => { ev.preventDefault(); save(); } });

export async function save() {
  if (U.saving || !changeCount() || hasProblems()) return;
  // A field that still has the focus has its `change` pending; the browser fires it when the fieldset below is disabled, i.e.
  // after the answer is in. Fire it now, so what is typed goes into the Save.
  const typing = document.activeElement;
  if (typing && typing !== document.body && $('settingsFields').contains(typing)) typing.blur();
  if (!changeCount() || hasProblems()) return;
  // turning on "Others may look" while a password is in force: the current password goes with it (access.js)
  const current = viewersPassword();
  if (current === '') {
    addNote('crit', '<b>Not saved.</b> Enter the current password under “Others may look”: turning it on needs it.');
    focusViewersPassword();
    return;
  }
  // the server asked for the current password for this change (askCurrent): it goes with the Save
  const asked = $('settingsCurrent').hidden ? undefined : $('settingsCurrentPw').value;
  if (asked === '') {
    addNote('crit', '<b>Not saved.</b> Enter the current password in the box above Save.');
    $('settingsCurrentPw').focus();
    return;
  }
  // lowering a "keep for" number deletes data older than it: say how much, and ask
  const lowered = loweredKinds();
  if (lowered.length && !confirmedLowering) {
    askConfirm(lowerText(lowered), 'Delete and save', () => { confirmedLowering = true; save().finally(() => { confirmedLowering = false; }); });
    return;
  }
  U.saving = true;
  updateChrome();
  syncAccess();
  const body = { base_revision: S.server.revision, values: S.draft.values, lists: S.draft.lists, secrets: S.draft.secrets, secret_targets: draftTargets(), secret_shown: shownTags() };
  if (current || asked) body.current_password = current || asked;
  let ask = null;
  try {
    // (lenient: a saved answer that is not JSON still counts as saved, as before)
    const res = await request(`/api/settings${U.draftSource ? `?source=${U.draftSource}` : ''}`, { method: 'PUT', json: body, lenient: true });
    const data = res.data || {};
    if (res.ok) await saved(data);
    else if (res.status === 409 && (data.errors || []).some((x) => String(x.where).startsWith('secrets.'))) await addressChanged(data);
    else if (res.status === 409) await conflicted(data);
    else if ((res.status === 403 || res.status === 429) && (data.errors || []).some((x) => x.where === 'current_password')) {
      // 429: the wrong-guess lock (or the current password typed for it was wrong): the error at current_password says which
      const at = res.status === 429 ? data.errors.find((x) => x.where === 'current_password').message : data.detail;
      ask = detailText(at, 'Enter the current password to save this change.');
      addNote('crit', `<b>Not saved.</b> ${escapeHtml(ask)}`);
    }
    else if (res.status === 400 || res.status === 422) {
      showServerErrors(data.errors || [], []);
      addNote('crit', `<b>Not saved.</b> ${escapeHtml(detailText(data.detail, 'The server refused the change.'))}`);
    } else addNote('crit', `<b>Not saved.</b> ${escapeHtml(detailText(data.detail, `The server answered ${res.status}.`))}`);
  } catch (e) {
    addNote('crit', '<b>Not saved.</b> The server could not be reached.');
  } finally {
    U.saving = false;
    updateChrome();
    syncAccess();
    if (ask && isOpen()) askCurrent(ask);
    else if (document.activeElement === document.body && isOpen()) $('settingsTitle').focus(); // the field that had the focus was disabled
  }
}

async function saved(result) {
  const applied = result.applied || [];
  pinned = result.tags && typeof result.tags === 'object' ? { ...result.tags } : null;
  hideCurrentPrompt();
  toast(result.summary || 'Settings saved');
  fetchNetworkInfo(); // the page's time zone may have changed
  const after = [];
  if ((result.live_failed || []).length) after.push({ level: 'warn', html: `<b>Saved, but not applied yet:</b> ${escapeHtml(sentence(result.live_failed))}. It applies at the next start.` });
  if ((result.restart_needed || []).length) after.push({ level: 'warn', html: `<b>Applies after a restart:</b> ${escapeHtml(sentence(result.restart_needed))}.` });
  clearDraft();
  U.validateSeq += 1; // an answer for the draft that was just saved would show its problems against nothing
  U.draftSource = '';
  stopPreview();
  try { await fetchState(); } catch (e) { after.push({ level: 'warn', html: 'Saved. The page could not re-read the settings; reopen it.' }); }
  setNotes(after);
  if (S.server) {
    if (!movedAfterSave()) renderAll(); // (one that shows a changed address draws the page with its note)
    fetchVersions().then((list) => { U.versions = list; renderVersions(); updateChrome(); }).catch(() => {});
  }
  refreshSettingsValues().then(() => bus.publish('settings:saved', applied)); // (the Incidents card regroups on it)
  refreshThemes(); // the default theme, the effects switch or a custom theme may have changed
  if (applied.includes('display.grafana_url')) grafanaLinks();
  if (applied.includes('devices')) setTimeout(() => location.reload(), 1500);
}

// The header's Grafana menu is drawn by the server into the page; after a Save of the Grafana address, refill it from the
// server's current links (shown or hidden with them) so the new address works without a reload.
async function grafanaLinks() {
  const box = document.getElementById('tbGrafana');
  const menu = document.getElementById('grafanaMenu');
  if (!box || !menu) return;
  try {
    const { ok, data: links } = await request('/api/settings/grafana-links', { cache: 'no-store' });
    if (!ok) return;
    menu.innerHTML = links.map((l) => `<a role="menuitem" href="${escapeHtml(l.url)}" title="${escapeHtml(l.title)}" target="_blank" rel="noopener noreferrer"><svg class="i" aria-hidden="true"><use href="#i-chart"/></svg>${escapeHtml(l.label)}<svg class="i sm" aria-hidden="true"><use href="#i-external"/></svg></a>`).join('');
    box.hidden = !links.length;
    document.getElementById('headerMenu')?.replaceChildren(); // the phone menu copies the links when it opens
  } catch (e) { /* the links follow at the next load */ }
}

// The tags of the webhook and ntfy addresses as the last Save committed them (PUT /api/settings `tags`), kept until the
// dialog closes or the page shows a change of them. The page reads the settings again right after a Save, and someone
// who watches for Saves could re-point an address in that moment: the page would show the new address (only its
// host), and a secret typed next would go there. With these, the next Save says the addresses that Save left, so it is
// refused (409) when one changed; and a re-read that shows a change drops the typed secrets and says so (review 6, N1).
let pinned = null;

export function forgetPins() { pinned = null; }

// The tag of every webhook and ntfy address as this page showed it (GET /api/settings, secrets[slot].tag), or as the
// last Save left it: a secret typed here goes to that address, or the server refuses the Save with 409 (review 5, R1).
function shownTags() {
  const now = Object.fromEntries(Object.entries((S.server && S.server.secrets) || {})
    .filter(([slot, st]) => slot.endsWith('.url') && st && st.tag).map(([slot, st]) => [slot, st.tag]));
  return pinned ? { ...now, ...pinned } : now;
}

// The typed header secrets and ntfy token, which would go to an address the person has not seen yet.
function dropTypedSecrets() {
  for (const slot of Object.keys(S.draft.secrets)) {
    if (slot.startsWith('webhook_header.') || slot === 'ntfy.token') setSecret(slot, undefined);
  }
}

// After a re-read (a Save's, a change of the sign-in's): when an address differs from what the last Save left, the page
// drops the typed secrets, says so and shows Alerts, where the address is. From then on it is the address the page
// showed. True when it did (the page is drawn).
export function movedAfterSave() {
  if (!pinned || !S.server) return false;
  const moved = Object.entries(pinned).filter(([slot, tag]) => {
    const st = (S.server.secrets || {})[slot];
    return st && st.tag && st.tag !== tag;
  }).map(([slot]) => slot);
  if (!moved.length) return false;
  for (const slot of moved) delete pinned[slot];
  dropTypedSecrets();
  renderAll();
  changed();
  addNote('crit', '<b>An address changed elsewhere right after your Save.</b> A webhook\'s or ntfy\'s address is not the one your Save left. Check it under Alerts before you type a secret for it; a secret you had typed was not kept.');
  gotoSection('alerts');
  return true;
}

// A webhook's or ntfy's address changed since the page showed it, while a secret for it was typed: nothing was saved.
// The page reads the addresses again and drops the typed header secrets and token, which go to an address the person
// has not seen yet: they check it under Alerts, where the page goes, and type them again.
async function addressChanged(data) {
  try { await fetchState(); } catch (e) { /* the note below still says what to do */ }
  pinned = null; // (the page shows the addresses as they are now)
  dropTypedSecrets();
  renderAll();
  changed();
  setNotes([{ level: 'crit', html: `<b>Not saved: an address changed.</b> ${escapeHtml(detailText(data.detail, 'A webhook\'s or ntfy\'s address changed since this page showed it.'))} It now shows the address it has, under Alerts.` }]);
  gotoSection('alerts');
}

async function conflicted(data) {
  const conflicts = data.conflicts || [];
  try { await fetchState(); } catch (e) { addNote('crit', '<b>Changed elsewhere,</b> and the page could not re-read the settings.'); return; }
  const named = conflictNames(conflicts);
  dropConflicts(conflicts);
  setNotes([{ level: 'warn', html: `<b>Changed elsewhere; kept theirs:</b> ${escapeHtml(named.join('; '))}. Your other changes are still here: press Save again.` }]);
  renderAll();
  changed();
  movedAfterSave();
}
