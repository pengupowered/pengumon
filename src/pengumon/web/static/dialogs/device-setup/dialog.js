// One sign-in form for every device (the device setup dialog), opened from a device card with the device's id. What
// the device reads and where it lives come from /api/devices (driver capabilities, host); the password is posted to
// /api/devices/{id}/credentials, which stores it on this host and tests it with one poll. The test reading goes to the
// device's cards at once (device-feed.js). A device whose driver says what it asks for (`sign_in`: an snmp device's
// community string, or its SNMPv3 user, authentication and privacy passwords) gets those labels, and the privacy
// password field only when it uses one. Passwords are never read back: the fields start empty. The request carries the
// device's `place` as the dialog showed it: a device moved while the dialog was open gets nothing (409), so a password
// only goes where the person typing it saw the device. A password the same as the one set where Pengumon is started
// (the environment, a secret file) sends that one to this address (`confirmed`). When wrong tries have locked that
// password (429) and Pengumon has a password, the answer says `ask_current`: a field for the current password shows,
// and what is typed there goes with the next try (review 6, N4).

import { registerActions } from '../../js/dispatch.js';
import { request } from '../../js/api.js';
import { state } from '../../js/state.js';
import { closeModal, keepKeyboard, openModal } from '../../js/modal.js';
import { deviceName } from '../../js/device-text.js';
import { escapeHtml } from '../../js/escape.js';
import { icon } from '../../js/dom.js';
import { publishDevice } from '../../js/device-feed.js';

const ERRORS = { // the last reading's failure, by the driver's error kind: its title
  auth: 'Sign-in refused', unreachable: 'Device not answering', timeout: 'Device not answering', unconfigured: 'Not signed in yet',
  protocol: 'The reading made no sense', unsupported: 'Not supported by this device'
};
const READS = { access_line: 'its line signal', wan_counters: 'WAN traffic', router_system: 'CPU and memory', client_inventory: 'the connected clients' };
let device = null;
let closeTimer = 0;

const $ = (id) => document.getElementById(id);

function showResult(level, html) {
  $('setupResult').innerHTML = html ? `<div class="result st-${level}">${icon(level === 'good' ? 'ok' : level === 'crit' ? 'down' : level === 'warn' ? 'warn' : 'unknown')}<span>${html}</span></div>` : '';
}

// The typed passwords do not stay in a hidden dialog, and a pending auto-close does not outlive it.
function wipe() {
  clearTimeout(closeTimer);
  for (const id of ['setupPassword', 'setupPrivacy', 'setupCurrent']) { $(id).value = ''; $(id).type = 'password'; }
  $('setupCurrentField').hidden = true;
}

export function openDeviceSetup(id) {
  clearTimeout(closeTimer);
  device = state.configuredDevices.find((d) => d.id === id) || null;
  if (!device || device.needs_sign_in === false) return;
  const [kind, ...rest] = String(device.label || '').split(' · '); // "<what it is> · <its name>"
  const given = rest.join(' · ');
  const name = /^[a-z]+$/.test(given) ? `the ${given}` : (given || deviceName(device)); // "modem" reads "the modem"; a model name stands alone
  $('setupTitle').textContent = `Set up ${name}`;
  $('setupMeta').textContent = rest.length ? kind : '';
  const reads = device.offers.map((c) => READS[c]).filter(Boolean);
  $('setupLead').textContent = `Pengumon signs in to ${name}'s admin page to read ${reads.length ? reads.join(', ') : 'its status'}. `
    + 'The password is kept on this computer only, in Pengumon\'s data folder, and is never sent anywhere else.';
  $('setupAddress').value = device.url || device.host || '';
  // A password held from this address (a move, a removed device added back, a lost record): say so on every hold, with
  // where it was last used when Pengumon knows. Anyone on the network can change settings without a password, so a
  // move the owner did not make is seen before the password is typed (review 5, R2).
  const held = !!device.password_hold;
  const last = held && device.password_last_used;
  const shown = escapeHtml(device.url || device.host || '');
  $('setupAddress').classList.toggle('setup-new-address', held);
  $('setupAddressHint').innerHTML = !held ? 'Set in Settings > Devices and services.'
    : last ? `${icon('warn')}<span><b>This address is new.</b> The password was last used at <code>${escapeHtml(last)}</code>. Check that this is really your device before you type its password; if you did not change it, fix the address in Settings > Devices and services instead.</span>`
    : `${icon('warn')}<span><b>This password has not been sent to this address before.</b> Pengumon has no record of where it was used. Check that <code>${shown}</code> is really your device before you type its password; if you did not set it, fix the address in Settings > Devices and services instead.</span>`;
  $('setupAddressHint').classList.toggle('setup-warn', held);
  const signIn = device.sign_in || {};
  $('setupUsernameField').hidden = signIn.username === null;
  $('setupUsernameLabel').textContent = signIn.username || 'Username';
  $('setupPasswordLabel').textContent = signIn.password || 'Password';
  $('setupPassword').placeholder = signIn.password ? '' : 'Admin password';
  const privacy = !!signIn.privacy_password;
  $('setupPrivacyField').hidden = !privacy;
  $('setupPrivacyLabel').textContent = signIn.privacy_password || 'Privacy password';
  const err = $('setupError');
  err.hidden = !device.error_message;
  if (device.error_message) err.innerHTML = `${icon('lock')}<div><b>${escapeHtml(ERRORS[device.error_kind] || 'The last reading failed')}</b>${escapeHtml(device.error_message)}</div>`;
  const env = device.id.toUpperCase().replace(/-/g, '_');
  const rule = 'A password set there wins over one saved here, and goes only to the address it was used at: to use it at this address, type the same password here.';
  $('setupSource').textContent = privacy
    ? `The sign-in can also come from the environment (PENGUMON_DEVICE_${env}_USERNAME, PENGUMON_DEVICE_${env}_PASSWORD, PENGUMON_DEVICE_${env}_PRIVACY_PASSWORD) `
      + `or secret files (pengumon_${device.id}_password, pengumon_${device.id}_privacy_password). ${rule}`
    : `The sign-in can also come from the environment (PENGUMON_DEVICE_${env}_USERNAME, PENGUMON_DEVICE_${env}_PASSWORD) `
      + `or a secret file (pengumon_${device.id}_password). ${rule}`;
  for (const [field, button, what] of [['setupPassword', 'btnShowPassword', 'password'], ['setupPrivacy', 'btnShowPrivacy', 'privacy password']]) {
    $(field).value = '';
    $(field).type = 'password';
    $(button).innerHTML = icon('eye');
    $(button).setAttribute('aria-label', `Show ${what}`);
  }
  $('setupPrivacy').required = privacy;
  $('setupCurrent').value = '';
  $('setupCurrentField').hidden = true;
  showResult('', '');
  openModal('deviceSetupModal');
  $('setupPassword').focus();
}

function togglePassword(button) {
  const input = $(button.dataset.arg === 'setupPrivacy' ? 'setupPrivacy' : 'setupPassword');
  const what = input.id === 'setupPrivacy' ? 'privacy password' : 'password';
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  button.innerHTML = icon(show ? 'eye-off' : 'eye');
  button.setAttribute('aria-label', show ? `Hide ${what}` : `Show ${what}`);
}

async function save(ev) {
  ev.preventDefault();
  if (!device) return;
  const dev = device; // the device that was tested, whatever dialog is open when the answer comes
  const result = (level, html) => { if (device === dev) showResult(level, html); }; // a late answer is not shown in another device's dialog
  const button = $('btnSaveSetup');
  const label = button.querySelector('span');
  button.disabled = true;
  label.textContent = 'Testing…';
  result('unknown', `Signing in to ${escapeHtml(dev.host || dev.id)}…`);
  try {
    const sent = { username: $('setupUsername').value.trim() || 'admin', password: $('setupPassword').value, place: dev.place || '' };
    if (!$('setupPrivacyField').hidden) sent.privacy_password = $('setupPrivacy').value;
    if (!$('setupCurrentField').hidden && $('setupCurrent').value) sent.current_password = $('setupCurrent').value;
    // (lenient: a proxy's error page, or an answer that is not JSON, is read as {})
    const res = await request(`/api/devices/${encodeURIComponent(dev.id)}/credentials`, { json: sent, lenient: true });
    const body = res.data || {};
    if (res.status === 429 && body.ask_current) {
      // the lock after wrong passwords, with a password set: the current one lets the right password through
      // (or the current password typed for it was wrong)
      const why = typeof body.detail === 'string' ? body.detail : 'Enter the current password to confirm it anyway.';
      result('warn', `<b>${/hour/.test(why) ? 'Too many wrong tries.' : 'Not saved.'}</b> ${escapeHtml(why)}`);
      if (device === dev) {
        $('setupCurrent').value = '';
        $('setupCurrentField').hidden = false;
        $('setupCurrent').focus();
      }
    } else if (res.status === 429) {
      // the route's limit (5 a minute) or the lock after wrong passwords (an hour): the server's sentence says which
      result('warn', typeof body.detail === 'string' && /hour/.test(body.detail)
        ? `<b>Too many wrong tries.</b> ${escapeHtml(body.detail)}`
        : '<b>Too many tries.</b> Wait a minute, then try again. Nothing was changed.');
    } else if (res.status === 409) {
      result('crit', `<b>The device changed while this was open.</b> ${escapeHtml(typeof body.detail === 'string' ? body.detail : 'Nothing was saved.')}`);
    } else if (res.ok && body.success) {
      const note = (body.confirmed || []).length
        ? ` It is the password from ${escapeHtml(body.confirmed.join(', '))}, which now goes to this address (and no longer to the one before).`
        : body.overridden_by ? ` Saved, but ${escapeHtml(body.overridden_by)} ranks above it: that one applies after the next start.` : '';
      const every = dev.poll_interval_seconds ? `within ${escapeHtml(String(dev.poll_interval_seconds))} s` : 'within one poll interval';
      result('good', `<b>Success: signed in and saved.</b> Readings resume ${every}.${note}`);
      $('setupPassword').value = '';
      $('setupPrivacy').value = '';
      $('setupCurrent').value = '';
      if (body.snapshot) publishDevice(dev.id, body.snapshot);
      closeTimer = setTimeout(() => { if (device === dev) closeModal('deviceSetupModal'); }, 1500);
    } else if (!res.ok && !body.error_kind && !body.snapshot) {
      // not a sign-in result (a damaged secrets file, a proxy's page): the server's own sentence, as it is
      result('crit', typeof body.detail === 'string' ? escapeHtml(body.detail) : `<b>The test failed.</b> The server answered HTTP ${res.status}.`);
    } else {
      const why = body.snapshot && body.snapshot.error_message ? body.snapshot.error_message : (typeof body.detail === 'string' ? body.detail : 'Check the password.');
      if (body.error_kind === 'unreachable' || body.error_kind === 'timeout') {
        result('warn', `<b>Device unreachable.</b> ${escapeHtml(why)} The password was stored; it is tried again at the next poll.`);
      } else if (!body.error_kind && body.snapshot && body.snapshot.status === 'unconfigured') {
        // saved, but not tried yet (the device waits between readings): no sign-in was refused
        result('warn', '<b>Saved.</b> It is tried at the next reading.');
      } else if (body.error_kind === 'auth' || !body.error_kind) {
        result('crit', `<b>Sign-in refused.</b> ${escapeHtml(why)} Nothing was changed on the device.`);
      } else {
        result('crit', `<b>The test failed.</b> ${escapeHtml(why)}`);
      }
    }
  } catch (e) {
    result('crit', `<b>The test failed:</b> ${escapeHtml(e.message)}`);
  } finally {
    button.disabled = false;
    label.textContent = 'Test and save';
  }
}

// The actions this module's markup names (see dispatch.js).
registerActions('click', {
  openDeviceSetup: (el) => openDeviceSetup(el.dataset.arg),
  toggleSetupPassword: (el) => togglePassword(el)
});
registerActions('submit', {
  saveDeviceCredentials: (el, ev) => save(ev)
});
keepKeyboard($('deviceSetupModal'), '#setupPassword', { onClose: wipe });
