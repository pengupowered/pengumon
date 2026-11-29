// The devices list editor of the Settings page (the "Devices" list of the "Devices and services" section).
//
// The list contract (design 7, `dialogs/settings/lists/<name>.js`): the default export has
//   render(container, items, ctx)  draws the cards from the saved items
//   collect()                      the items as they are in the draft now (what the PUT sends under lists.devices)
//   problems(errors)               shows server messages ([{where, message}]) under their fields; returns the ones it
//                                  could not place
// and ctx is { schema, markDirty(), canEdit(), openDeviceSetup(id), itemErrors }. `schema` is the /api/settings/schema
// body (lists.devices.item_fields and lists.devices.drivers[driver].options generate the form); `itemErrors` is
// `lists.devices.errors` of GET /api/settings: item id -> why that device is not running.
//
// Passwords never come here: a device's sign-in is entered in the device-setup dialog (ctx.openDeviceSetup) and kept
// in secrets.json. A saved password is only sent where it was entered: saving a new address, kind or certificate check
// for a device removes it, and the card then says the device needs its password again (`password_hold` of
// /api/devices; placeNote warns while the draft would do that). The id of a saved device is read-only (its history and sign-in are kept under it); to change it,
// remove the device and add it again. Nothing is applied until the page saves.

import { registerActions } from '../../../js/dispatch.js';
import { state } from '../../../js/state.js';
import { bus } from '../../../js/bus.js';
import { gapList } from '../../../js/gaps.js';
import { escapeHtml } from '../../../js/escape.js';
import { icon } from '../../../js/dom.js';
import { clone } from '../model.js';
import { request } from '../../../js/api.js';

// The guide for a device neither generic kind reads (docs/adding-a-device.md).
const ADDING_DOC = 'https://github.com/pengupowered/pengumon/blob/main/docs/adding-a-device.md';
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const e = escapeHtml;

let root = null;
let ctx = null;
let drivers = {};
let items = [];          // the draft, in order: working copies with an extra `_key` (stable across edits) and `_saved`
let removed = [];        // saved devices taken out of the draft: shown with Undo, not collected
let open = new Set();    // _keys of the expanded cards
let serverErrors = {};   // _key -> { field: message } from problems()
let seq = 0;
let picker = null;       // the add flow: null (the Add button), 'kinds' (what kind of device) or 'other' (My router isn't listed)

const spec = () => (ctx && ctx.schema && ctx.schema.lists && ctx.schema.lists.devices) || { drivers: {}, item_fields: [] };
const driverOf = (item) => drivers[item.driver] || { label: item.driver, options: [], url_schemes: ['http', 'https'], default_poll_seconds: null, min_poll_seconds: 0, default_username: 'admin', needs_sign_in: true };

function fromSaved(raw) {
  const item = { ...clone(raw), tls: { verify: true, ca_file: null, ...(raw.tls || {}) }, options: { ...(raw.options || {}) }, _key: `d${++seq}`, _saved: true };
  item._place = placeOf(item); // as saved: a change of it costs the saved password (placeNote)
  return item;
}

function hostOf(url) {
  try { return new URL(url).hostname || url; } catch { return url || ''; }
}

// The device as a person names it: its display name, else what it is and where ("Cable modem · 192.0.2.1"), never
// its id (the id is in the form, for experts).
function nameOf(item) {
  if (item.model && item.model.trim()) return item.model.trim().replace(/_/g, ' ');
  const kind = driverOf(item).label || 'Device';
  const host = hostOf((item.url || '').trim());
  return host ? `${kind} · ${host}` : kind;
}

function suggestId(driver) {
  const base = (driver || 'device').replace(/[^A-Za-z0-9_-]/g, '_');
  const taken = new Set([...items, ...removed].map((i) => i.id));
  if (!taken.has(base)) return base;
  let n = 2;
  while (taken.has(`${base}${n}`)) n += 1;
  return `${base}${n}`;
}

// ---- local checks (the server's validation is the real one; these show the obvious at once) ----

function localProblems(item) {
  const out = {};
  const id = (item.id || '').trim();
  if (!id) out.id = 'Give the device an id.';
  else if (!ID_RE.test(id)) out.id = 'Use 1-64 letters, digits, hyphens or underscores.';
  else if (items.filter((i) => i.id.trim().toLowerCase().replace(/-/g, '_') === id.toLowerCase().replace(/-/g, '_')).length > 1) out.id = 'Another device has this id (ids that differ only in case or - versus _ share their sign-in variables).';
  const schemes = driverOf(item).url_schemes || ['http', 'https'];
  const url = (item.url || '').trim();
  if (!url) out.url = 'Enter the address of the device.';
  else if (!schemes.some((s) => url.startsWith(`${s}://`))) out.url = `The address must start with ${schemes.map((s) => `${s}://`).join(' or ')}.`;
  else if (/\/\/[^/]*@/.test(url)) out.url = 'The address must not contain a user name or password.';
  const poll = item.poll_interval_seconds;
  if (poll !== null && poll !== undefined && !(Number(poll) > 0)) out.poll_interval_seconds = 'Must be more than 0 seconds.';
  if (item.tls && item.tls.ca_file && item.tls.verify === false) out['tls.ca_file'] = 'A CA file is only used to verify the certificate; turn verification on or clear this.';
  return out;
}

// A device added from the picker and not typed into yet (no address, no field touched) is not a change and has no error:
// nothing is shown, and nothing is saved, until the person types.
const pristine = (item) => !item._saved && !item._typed && !(item.url || '').trim();
const shownProblems = (item) => (pristine(item) ? {} : localProblems(item));

const problemOf = (item, field) => shownProblems(item)[field] || (serverErrors[item._key] || {})[field] || '';

// ---- markup ----

function field(item, name, label, control, hint = '') {
  const message = problemOf(item, name);
  return `<div class="field dv-f${message ? ' invalid' : ''}"><label>${e(label)}${control}</label>`
    + (hint ? `<span class="hint">${hint}</span>` : '')
    + `<span class="dv-err" data-err="${e(name)}" role="${message ? 'alert' : 'none'}">${e(message)}</span></div>`;
}

// A map option's rows in the order they are on the page, as [key, value] pairs: an object would order integer-like
// keys first and drop the rows whose key is still empty, so the row a person points at would not be entry N of the object.
function pairsOf(item, name) {
  item._maps = item._maps || {};
  if (!item._maps[name]) item._maps[name] = Object.entries(item.options[name] || {});
  return item._maps[name];
}
const mapOf = (pairs) => Object.fromEntries(pairs.filter(([k]) => k !== ''));

function optionControl(item, opt) {
  const current = item.options[opt.name];
  const common = `data-opt="${e(opt.name)}"`;
  if (opt.type === 'boolean') {
    const on = current === undefined ? opt.default !== false : current;
    return `<input type="checkbox" ${common} ${on ? 'checked' : ''}>`;
  }
  if (opt.type === 'map') {
    const rows = pairsOf(item, opt.name);
    return `<div class="dv-map" ${common}>${rows.map(([k, v], n) => `<div class="dv-map-row"><input class="input" data-map-k="${n}" value="${e(k)}" placeholder="Key" aria-label="Key"><input class="input" data-map-v="${n}" value="${e(v)}" placeholder="Value" aria-label="Value">`
      + `<button type="button" class="btn sm icon" data-action="settingsDeviceAct" data-act="map-del" data-opt="${e(opt.name)}" data-n="${n}" aria-label="Remove this entry" data-needs-edit>${icon('close')}</button></div>`).join('')}`
      + `<button type="button" class="btn sm" data-action="settingsDeviceAct" data-act="map-add" data-opt="${e(opt.name)}" data-needs-edit>${icon('plus')}Add an entry</button></div>`;
  }
  if (opt.type === 'choice' && opt.choices) {
    return `<select class="input" ${common}>${opt.choices.map((c) => `<option value="${e(c)}"${String(current === undefined ? opt.default : current) === String(c) ? ' selected' : ''}>${e(c)}</option>`).join('')}</select>`;
  }
  if (opt.type === 'number' || opt.type === 'integer') {
    const min = opt.min !== null && opt.min !== undefined ? ` min="${opt.min}"` : '';
    const max = opt.max !== null && opt.max !== undefined ? ` max="${opt.max}"` : '';
    return `<input class="input" type="number" inputmode="decimal" step="${opt.type === 'integer' ? 1 : 'any'}"${min}${max} ${common} value="${current === undefined || current === null ? '' : e(current)}" placeholder="${opt.default === null || opt.default === undefined ? '' : `Standard: ${e(opt.default)}`}">`;
  }
  return `<input class="input" type="text" ${common} value="${current === undefined || current === null ? '' : e(current)}" placeholder="${opt.default === null || opt.default === undefined ? '' : `Standard: ${e(opt.default)}`}">`;
}

const OPTION_LABEL = (name) => name.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

// An option with `shown_when` ({sibling: value}) is shown, and saved, only while each named sibling has that value (an
// snmp device's SNMPv3 options: version "3"); a sibling not set counts as its default.
function optionValue(item, name) {
  const opt = (driverOf(item).options || []).find((o) => o.name === name);
  const value = item.options[name];
  return value === undefined ? (opt ? opt.default : undefined) : value;
}
const optionShown = (item, opt) => !opt.shown_when || Object.entries(opt.shown_when).every(([name, want]) => String(optionValue(item, name)) === String(want));
const shownOptions = (item) => (driverOf(item).options || []).filter((opt) => optionShown(item, opt));
// The options others depend on: changing one draws the card again
const controlling = (item) => new Set((driverOf(item).options || []).flatMap((opt) => Object.keys(opt.shown_when || {})));

function optionsMarkup(item) {
  const options = shownOptions(item);
  if (!options.length) return '';
  return `<fieldset class="dv-opts"><legend>${e(driverOf(item).label)} options</legend>${options.map((opt) => {
    const wrap = `<div class="field dv-f${opt.type === 'boolean' ? ' dv-check' : ''}"><label>${opt.type === 'boolean' ? `${optionControl(item, opt)}<span>${e(OPTION_LABEL(opt.name))}</span>` : `${e(OPTION_LABEL(opt.name))}${opt.type === 'map' ? '' : optionControl(item, opt)}`}</label>`
      + `${opt.type === 'map' ? optionControl(item, opt) : ''}`
      + `<span class="dv-err" data-err="options.${e(opt.name)}">${e((serverErrors[item._key] || {})[`options.${opt.name}`] || '')}</span></div>`;
    return wrap;
  }).join('')}</fieldset>`;
}

function formMarkup(item) {
  const d = driverOf(item);
  const floor = d.min_poll_seconds > 0 ? ` At least ${e(d.min_poll_seconds)} s: a lower value is raised to it.` : '';
  const driverSelect = `<select class="input" data-f="driver">${Object.keys(drivers).sort().map((k) => `<option value="${e(k)}"${k === item.driver ? ' selected' : ''}>${e(drivers[k].label || k)}</option>`).join('')}</select>`;
  const placeholder = (d.url_schemes || ['http']).includes('snmp') ? 'snmp://192.0.2.1' : 'http://192.0.2.1';
  const signIn = d.needs_sign_in !== false;
  return `<div class="dv-form">`
    + field(item, 'id', 'Id', `<input class="input mono" data-f="id" value="${e(item.id)}" maxlength="64" autocomplete="off" spellcheck="false"${item._saved ? ' readonly' : ''}>`,
      item._saved ? 'Fixed once saved: its history and sign-in are kept under this id.' : 'Letters, digits, - and _. Fixed once saved.')
    + field(item, 'driver', 'Kind of device', driverSelect)
    + field(item, 'url', 'Address', `<input class="input mono" data-f="url" value="${e(item.url)}" maxlength="255" placeholder="${placeholder}" autocomplete="off" spellcheck="false">`,
      `Must start with ${(d.url_schemes || ['http', 'https']).map((s) => `${e(s)}://`).join(' or ')}. `
      + (signIn ? 'No user name or password: the sign-in is entered with Set up.'
        : 'The router\'s address is enough; if it does not answer, use the address of its UPnP description, such as http://192.0.2.1:5000/rootDesc.xml. This device needs no password.'))
    + field(item, 'model', 'Display name', `<input class="input" data-f="model" value="${e(item.model || '')}" maxlength="100" placeholder="Optional">`, 'Shown on the device card when the device does not report a model.')
    + (signIn && ctx.canEdit() ? field(item, 'username', 'User name', `<input class="input" data-f="username" value="${e(item.username || '')}" maxlength="64" placeholder="${e(d.default_username || 'admin')}" autocomplete="off">`, d.username_hint ? e(d.username_hint) : '') : '')
    + field(item, 'poll_interval_seconds', 'Poll every (seconds)', `<input class="input" type="number" inputmode="decimal" min="0" step="any" data-f="poll_interval_seconds" value="${item.poll_interval_seconds === null || item.poll_interval_seconds === undefined ? '' : e(item.poll_interval_seconds)}" placeholder="Standard: ${e(d.default_poll_seconds)}">`,
      `Standard: ${e(d.default_poll_seconds)} s.${floor}`)
    + `<div class="field dv-f dv-check"><label><input type="checkbox" data-f="enabled"${item.enabled === false ? '' : ' checked'}><span>Poll this device</span></label><span class="hint">Switched off, it stays listed and says so.</span></div>`
    + `<fieldset class="dv-opts"><legend>Certificate (https addresses)</legend>`
    + `<div class="field dv-f dv-check"><label><input type="checkbox" data-f="tls.verify"${item.tls.verify === false ? '' : ' checked'}><span>Check the device's certificate</span></label><span class="hint">Turn off for a certificate the device made itself.</span></div>`
    + (ctx.canEdit() ? field(item, 'tls.ca_file', 'CA file', `<input class="input mono" data-f="tls.ca_file" value="${e(item.tls.ca_file || '')}" placeholder="Optional, a path on this host">`, 'A PEM file to check the certificate against, for a home CA or the device\'s own certificate.') : '')
    + `</fieldset>`
    + (ctx.canEdit() ? optionsMarkup(item) : '<p class="hint">The sign-in user name, the CA file and the device\'s own options are shown to the signed-in owner only.</p>')
    + `</div>`;
}

function summaryMarkup(item) {
  const d = driverOf(item);
  const live = (state.configuredDevices || []).find((x) => x.id === item.id);
  const chips = [];
  if (item.model && item.model.trim()) { // the title is the display name: what it is and where go in chips
    chips.push(`<span class="chip">${e(d.label || item.driver)}</span>`);
    const host = hostOf(item.url);
    if (host) chips.push(`<span class="chip mono">${e(host)}</span>`);
  }
  if (item.enabled === false) chips.push('<span class="chip">Disabled</span>');
  if (!item._saved) chips.push('<span class="chip st st-warn">New</span>');
  else if (live && live.password_hold === 'enter_again') chips.push('<span class="chip st st-warn" data-hold>Needs the password again</span>');
  else if (live && live.password_hold === 'confirm_in_setup') chips.push('<span class="chip st st-warn" data-hold>Confirm the password</span>');
  else if (live && live.has_credentials === false && item.enabled !== false) chips.push('<span class="chip st st-warn">Not set up</span>');
  return chips.join('');
}

// Where the device's password may go: its kind, the address's scheme, host and port, the certificate check and the
// driver's options that change how the password travels (`place_options`: SNMP's version, security level and
// protocols). A saved password is only sent there (pengumon.secret_binding), so changing one of them removes it at Save.
function placeOf(item) {
  let origin = (item.url || '').trim();
  try { const u = new URL(origin); origin = `${u.protocol}//${u.host}`; } catch { /* as typed */ }
  const options = (driverOf(item).place_options || []).map((name) => String(optionValue(item, name)));
  return JSON.stringify([item.driver, origin, item.tls.verify !== false, (item.tls.ca_file || '').trim() || null, options]);
}

// The line on a saved device's form that says why it has no password now, or what Save will do to its password.
function placeNote(item) {
  const live = (state.configuredDevices || []).find((x) => x.id === item.id);
  if (!item._saved || !live) return '';
  const note = (text) => `<p class="dv-hold" role="status">${icon('lock')}<span>${text}</span></p>`;
  if (item._place && placeOf(item) !== item._place && live.has_credentials) {
    return note('Saving this new address, kind or certificate check stops sending the device\'s password: a password is only sent where it was entered. Enter it again with Set up after saving.');
  }
  if (live.password_hold === 'enter_again') return note('Its address, kind or certificate check changed, so its saved password was removed: a password is only sent where it was entered. Enter it again with Set up.');
  if (live.password_hold === 'confirm_in_setup') return note('Its password comes from where Pengumon is started (an environment variable or a secret file) and is only sent where it was used before. To send it to this address, enter the same password with Set up.');
  return '';
}

// The readings the device would not give, or gave only roughly, as its last poll said (the live summary's `gaps`; the
// Router card shows each as a chip, js/gaps.js): one look here covers every card.
function gapsMarkup(item) {
  const gaps = gapList(((bus.last('devices') || {})[item.id]) || null);
  if (!gaps.length) return '';
  return `<div class="dv-gaps"><p class="dv-gaps-t">${icon('info')}<span>Readings it doesn't give Pengumon</span></p><ul>`
    + gaps.map((g) => `<li><b>${e(g.title)}.</b> ${e(g.why)}${g.fix ? ` <span class="dv-gaps-fix">${e(g.fixLabel)}: ${e(g.fix)}</span>` : ''}</li>`).join('')
    + '</ul></div>';
}

function cardMarkup(item, index) {
  const expanded = open.has(item._key) || !ctx.canEdit();
  const live = (state.configuredDevices || []).find((x) => x.id === item.id); // an SNMPv3 noAuthNoPriv device has no sign-in
  const failure = (ctx.itemErrors || {})[item.id];
  const local = Object.values(shownProblems(item)).length || Object.keys(serverErrors[item._key] || {}).length;
  return `<li class="dv-card${expanded ? ' open' : ''}${local ? ' bad' : ''}" data-key="${e(item._key)}">`
    // a viewer's cards are all open, with a plain title: a button inside the disabled settings fieldset takes no click
    + `<div class="dv-head">${ctx.canEdit() ? `<button type="button" class="dv-toggle" data-action="settingsDeviceAct" data-act="toggle" aria-expanded="${expanded}" aria-controls="dv-body-${e(item._key)}">${icon('chevron')}<span class="dv-title">${e(nameOf(item))}</span></button>`
      : `<span class="dv-toggle"><span class="dv-title">${e(nameOf(item))}</span></span>`}`
    + `<span class="dv-chips">${summaryMarkup(item)}</span>`
    + (ctx.canEdit() ? `<span class="dv-tools"><button type="button" class="btn sm icon" data-action="settingsDeviceAct" data-act="up" aria-label="Move ${e(nameOf(item))} up"${index === 0 ? ' disabled' : ''} data-needs-edit>${icon('up')}</button>`
    + `<button type="button" class="btn sm icon dv-down" data-action="settingsDeviceAct" data-act="down" aria-label="Move ${e(nameOf(item))} down"${index === items.length - 1 ? ' disabled' : ''} data-needs-edit>${icon('up')}</button></span>` : '') + `</div>`
    + (failure ? `<div class="dv-fail" role="alert">${icon('warn')}<span>${e(failure)}</span></div>` : '')
    + (failure ? '' : gapsMarkup(item))
    + (local ? `<div class="dv-fail" role="alert">${icon('warn')}<span>${e(Object.values(shownProblems(item))[0] || Object.values(serverErrors[item._key])[0])}</span></div>` : '')
    + `<div class="dv-body" id="dv-body-${e(item._key)}"${expanded ? '' : ' hidden'}><div class="dv-hold-slot">${expanded ? placeNote(item) : ''}</div>${expanded ? formMarkup(item) : ''}`
    + (ctx.canEdit() ? `<div class="dv-actions">`
    + (driverOf(item).needs_sign_in === false || (live && live.needs_sign_in === false) ? ''
      : item._saved ? `<button type="button" class="btn sm" data-action="settingsDeviceAct" data-act="setup" data-needs-edit>${icon('lock')}Set up the sign-in</button>`
      : '<span class="hint">Save first, then use Set up to enter the device\'s password.</span>')
    + `<button type="button" class="btn sm danger" data-action="settingsDeviceAct" data-act="remove" data-needs-edit>Remove</button></div>` : '') + `</div></li>`;
}

// What Save does to the path hops that read this device (the path editor's "device" link): they are unlinked, not deleted.
function hopsText(item) {
  if (!item._hops) return 'Path hops linked to it will be unlinked.';
  if (!item._hops.length) return 'No path hop is linked to it.';
  return `Path hops linked to it will be unlinked, and stop showing its readings: ${item._hops.map(e).join(', ')}.`;
}

async function findHops(item) {
  try {
    const res = await request('/api/path', { cache: 'no-store' });
    if (!res.ok) return;
    item._hops = (res.data.hops || []).filter((h) => h.device_id === item.id).map((h) => h.name);
    if (removed.includes(item)) draw();
  } catch (err) { /* the general sentence stays */ }
}


// ---- the add flow: a kind of device first, nothing pre-selected ----

const labelOf = (name) => (drivers[name] && drivers[name].label) || name;
const pickerOf = (name) => (drivers[name] && drivers[name].picker) || {};

// What each kind says about itself (what it gives, how well it was tested) comes from the server (the schema's driver
// `picker`): the dashboard names no vendor. A driver with none still gets a card.
function kindCard(name) {
  const k = pickerOf(name);
  const chip = k.tested ? `<span class="chip${k.tested_level ? ` st st-${e(k.tested_level)}` : ''}">${e(k.tested)}</span>` : '';
  return `<button type="button" class="dv-kind" data-action="settingsDeviceAct" data-act="pick" data-driver="${e(name)}" data-needs-edit>`
    + `<span class="dv-kind-top"><span class="dv-kind-ic">${icon(k.icon || 'router')}</span><b>${e(labelOf(name))}</b></span>`
    + `<span class="dv-kind-d">${e(k.gives || 'No description yet.')}</span>`
    + (k.models ? `<span class="dv-kind-r">${e(k.models)}</span>` : '')
    + (chip ? `<span>${chip}</span>` : '') + '</button>';
}

// The kinds in the order the server gives them, then by name; the generic ones are on the page of the unlisted.
const kindsOf = (generic) => Object.keys(drivers).filter((n) => !!pickerOf(n).generic === generic)
  .sort((a, b) => (pickerOf(a).order ?? 99) - (pickerOf(b).order ?? 99) || a.localeCompare(b));

function pickerMarkup() {
  return `<div class="dv-pick" role="group" aria-labelledby="dvPickTitle"><h4 class="set-group-t" id="dvPickTitle">What kind of device is it?</h4>`
    + `<p class="fine top">Pick the kind. The form then asks for its address. Each kind says how well it has been tested.</p>`
    + `<div class="dv-kinds">${kindsOf(false).map(kindCard).join('')}`
    + `<button type="button" class="dv-kind dv-kind-other" data-action="settingsDeviceAct" data-act="other" data-needs-edit>`
    + `<span class="dv-kind-top"><span class="dv-kind-ic">${icon('info')}</span><b>My router isn't listed</b></span>`
    + `<span class="dv-kind-d">A router from another maker, a switch or a NAS: two generic ways may still work.</span>`
    + `<span class="dv-kind-r">Shows what each gives you</span></button></div>`
    + `<div class="dv-pick-foot"><button type="button" class="btn" data-action="settingsDeviceAct" data-act="picker-cancel" data-needs-edit>Cancel</button></div></div>`;
}

function otherMarkup() {
  const card = (name) => {
    const k = pickerOf(name);
    return `<div class="dv-kind dv-kind-generic"><span class="dv-kind-top"><span class="dv-kind-ic">${icon(k.icon || 'router')}</span><b>${e(labelOf(name))}</b></span>`
      + `<span class="dv-kind-d">${e(k.gives || '')}</span><span class="dv-kind-r">${e(k.gets || '')}</span>`
      + (k.tested ? `<span><span class="chip">${e(k.tested)}</span></span>` : '')
      + `<span><button type="button" class="btn sm" data-action="settingsDeviceAct" data-act="pick" data-driver="${e(name)}" data-needs-edit>Use ${e(labelOf(name))}</button></span></div>`;
  };
  return `<div class="dv-pick"><button type="button" class="plain-btn" data-action="settingsDeviceAct" data-act="picker-back" data-needs-edit>‹ Back to the kinds</button>`
    + `<h4 class="set-group-t">Your router isn't listed</h4>`
    + `<p class="lead-p">Pengumon has no driver for it by name, but two standards are read by many routers and other devices. They give less than a named driver, and both are best effort: UPnP has been read from one real router, SNMP only in a lab. A device is optional: path health, incidents and reports work without one.</p>`
    + `<div class="dv-kinds dv-generic">${kindsOf(true).map(card).join('')}</div>`
    + `<p class="fine">Neither one reads your device? <a href="${e(ADDING_DOC)}" target="_blank" rel="noopener noreferrer">Adding a device</a> shows how to teach Pengumon to read it.</p></div>`;
}

function draw() {
  if (!root) return;
  const removedMarkup = removed.length
    ? `<ul class="dv-removed">${removed.map((r, n) => `<li><span><b>${e(nameOf(r))}</b> will be removed when you save. Its stored readings stay until retention removes them. ${hopsText(r)}</span> <button type="button" class="btn sm" data-action="settingsDeviceAct" data-act="undo" data-n="${n}" data-needs-edit>Undo</button></li>`).join('')}</ul>` : '';
  root.innerHTML = `<div class="dv"><ul class="dv-list">${items.map(cardMarkup).join('')}</ul>`
    + (items.length || picker ? '' : `<p class="empty compact">${ctx.canEdit() ? 'No devices yet. Pengumon then monitors only the probes of the path.' : 'No devices.'}</p>`)
    + removedMarkup
    + (ctx.canEdit() ? (picker === 'kinds' ? pickerMarkup() : picker === 'other' ? otherMarkup() : `<div class="dv-add"><button type="button" class="btn" data-action="settingsDeviceAct" data-act="add" data-needs-edit>${icon('plus')}Add a device</button></div>`) : '') + `</div>`;
  if (!ctx.canEdit()) {
    root.querySelectorAll('input, select, button[data-needs-edit]').forEach((el) => { if (el.dataset.act !== 'toggle') el.disabled = true; });
  }
}

// ---- events ----

function itemOf(el) {
  const card = el.closest('.dv-card');
  return card ? items.find((i) => i._key === card.dataset.key) : null;
}

function refreshCard(item) {
  const card = root.querySelector(`.dv-card[data-key="${item._key}"]`);
  if (!card) return;
  card.querySelector('.dv-chips').innerHTML = summaryMarkup(item);
  card.querySelector('.dv-title').textContent = nameOf(item);
  const hold = card.querySelector('.dv-hold-slot');
  if (hold && !card.querySelector('.dv-body').hidden) hold.innerHTML = placeNote(item);
  card.classList.toggle('bad', !!Object.keys(shownProblems(item)).length || !!Object.keys(serverErrors[item._key] || {}).length);
  card.querySelectorAll('[data-err]').forEach((el) => {
    const message = problemOf(item, el.dataset.err);
    el.textContent = message;
    el.closest('.dv-f').classList.toggle('invalid', !!message);
  });
}

function setPath(item, path, value) {
  if (path.startsWith('tls.')) item.tls[path.slice(4)] = value;
  else item[path] = value;
}

function onInput(ev) {
  const el = ev.target;
  const item = itemOf(el);
  if (!item || !ctx.canEdit()) return;
  if (el.dataset.f) {
    const f = el.dataset.f;
    let value = el.type === 'checkbox' ? el.checked : el.value;
    if (f === 'poll_interval_seconds') value = el.value === '' ? null : Number(el.value);
    else if (f === 'tls.ca_file' || f === 'model') value = el.value === '' ? null : el.value;
    item._typed = true;
    if (f === 'driver') { item.driver = value; item.options = {}; item._maps = {}; open.add(item._key); draw(); ctx.markDirty(); return; }
    setPath(item, f, value);
    if (serverErrors[item._key]) delete serverErrors[item._key][f];
  } else if (el.dataset.opt && !el.closest('.dv-map')) {
    const name = el.dataset.opt;
    if (el.type === 'checkbox') item.options[name] = el.checked;
    else if (el.value === '') delete item.options[name];
    else item.options[name] = el.type === 'number' ? Number(el.value) : el.value;
    if (controlling(item).has(name)) {
      draw();
      root.querySelector(`.dv-card[data-key="${item._key}"] [data-opt="${name}"]`)?.focus();
      ctx.markDirty();
      return;
    }
  } else if (el.dataset.mapK !== undefined || el.dataset.mapV !== undefined) {
    const map = el.closest('.dv-map');
    const rows = [...map.querySelectorAll('.dv-map-row')].map((r) => [r.querySelector('[data-map-k]').value.trim(), r.querySelector('[data-map-v]').value]);
    (item._maps = item._maps || {})[map.dataset.opt] = rows;
    item.options[map.dataset.opt] = mapOf(rows);
  } else return;
  refreshCard(item);
  ctx.markDirty();
}

function move(item, by) {
  const at = items.indexOf(item);
  const to = at + by;
  if (to < 0 || to >= items.length) return;
  items.splice(at, 1);
  items.splice(to, 0, item);
  draw();
  ctx.markDirty();
}

function onClick(el) {
  if (!root || el.disabled || !root.contains(el)) return;
  const act = el.dataset.act;
  const item = itemOf(el);
  if (act === 'toggle' && item) {
    if (open.has(item._key)) open.delete(item._key); else open.add(item._key);
    draw();
    return;
  }
  if (!ctx.canEdit()) return;
  if (act === 'add') {
    picker = 'kinds';
    draw();
    root.querySelector('.dv-kind')?.focus();
  } else if (act === 'other' || act === 'picker-back' || act === 'picker-cancel') {
    picker = act === 'other' ? 'other' : act === 'picker-back' ? 'kinds' : null;
    draw();
    (root.querySelector(act === 'picker-cancel' ? '[data-act=add]' : '.dv-pick .plain-btn, .dv-kind') || root).focus?.();
  } else if (act === 'pick') {
    const driver = el.dataset.driver;
    if (!drivers[driver]) return;
    const fresh = { id: suggestId(driver), driver, url: '', enabled: true, poll_interval_seconds: null, username: '', tls: { verify: true, ca_file: null }, model: null, options: {}, _key: `d${++seq}`, _saved: false };
    items.push(fresh);
    open.add(fresh._key);
    picker = null;
    draw();
    root.querySelector(`.dv-card[data-key="${fresh._key}"] [data-f=url]`)?.focus();
    ctx.markDirty();
  } else if (act === 'remove' && item) {
    items.splice(items.indexOf(item), 1);
    open.delete(item._key);
    if (item._saved) { removed.push(item); findHops(item); }
    draw();
    ctx.markDirty();
  } else if (act === 'undo') {
    const back = removed.splice(Number(el.dataset.n), 1)[0];
    if (back) { items.push(back); draw(); ctx.markDirty(); }
  } else if (act === 'up' && item) move(item, -1);
  else if (act === 'down' && item) move(item, 1);
  else if (act === 'setup' && item) ctx.openDeviceSetup(item.id);
  else if ((act === 'map-add' || act === 'map-del') && item) {
    const rows = pairsOf(item, el.dataset.opt).slice();
    if (act === 'map-add') rows.push(['', '']);
    else rows.splice(Number(el.dataset.n), 1);
    item._maps[el.dataset.opt] = rows;
    item.options[el.dataset.opt] = mapOf(rows);
    draw();
    ctx.markDirty();
  }
}

// The buttons of a card (Add, Remove, Move, Undo, Set up the sign-in, map entries) name `data-action="settingsDeviceAct"` and what
// they do in data-act.
registerActions('click', { settingsDeviceAct: (el) => onClick(el) });

// ---- the module ----

function cleaned(item) {
  const out = { id: item.id.trim(), driver: item.driver, url: item.url.trim(), enabled: item.enabled !== false };
  if (item.poll_interval_seconds !== null && item.poll_interval_seconds !== undefined) out.poll_interval_seconds = item.poll_interval_seconds;
  if (item.username && item.username.trim()) out.username = item.username.trim();
  if (item.model && item.model.trim()) out.model = item.model.trim();
  const tls = { verify: item.tls.verify !== false };
  if (item.tls.ca_file && item.tls.ca_file.trim()) tls.ca_file = item.tls.ca_file.trim();
  if (!tls.verify || tls.ca_file) out.tls = tls;
  const options = {};
  const hidden = new Set((driverOf(item).options || []).filter((opt) => !optionShown(item, opt)).map((opt) => opt.name));
  for (const [name, v] of Object.entries(item.options || {})) {
    if (v === '' || v === null || v === undefined || hidden.has(name)) continue; // a hidden option is not saved
    if (typeof v === 'object' && !Array.isArray(v)) {  // a map: rows without a key are not entries
      const rows = Object.fromEntries(Object.entries(v).filter(([k]) => k !== ''));
      if (Object.keys(rows).length) options[name] = rows;
    } else options[name] = v;
  }
  if (Object.keys(options).length) out.options = options;
  return out;
}

export default {
  id: 'devices',

  render(container, saved, context) {
    root = container;
    ctx = context;
    picker = null;
    drivers = spec().drivers || {};
    items = (saved || []).map(fromSaved);
    removed = [];
    open = new Set();
    serverErrors = {};
    root.classList.add('dv-root');
    if (!root.dataset.dvBound) {  // one input/change listener pair per container, however often the list is drawn again
      root.addEventListener('input', onInput);
      root.addEventListener('change', onInput);
      root.dataset.dvBound = '1';
    }
    draw();
  },

  collect() {
    return items.filter((i) => !pristine(i)).map(cleaned);
  },

  // The editor's own checks, for the page to block Save on: one message per problem.
  localProblems() {
    return items.flatMap((i) => Object.entries(shownProblems(i)).map(([where, message]) => ({ where: `lists.devices[${items.indexOf(i)}].${where}`, message })));
  },

  problems(errors) {
    const before = JSON.stringify([serverErrors, [...open]]);
    serverErrors = {};
    const unplaced = [];
    for (const err of errors || []) {
      const byIndex = /^lists\.devices\[(\d+)\](?:\.(.+))?$/.exec(err.where);
      const byId = /^devices\.([^.]+)(?:\.(.+))?$/.exec(err.where);
      let item = null;
      let fieldName = '';
      if (byIndex) { item = items[Number(byIndex[1])]; fieldName = byIndex[2] || ''; }
      else if (byId) { item = items.find((i) => i.id === byId[1]); fieldName = byId[2] || ''; }
      if (!item) { unplaced.push(err); continue; }
      (serverErrors[item._key] = serverErrors[item._key] || {})[fieldName || 'id'] = err.message;
      open.add(item._key);
    }
    // Every validation answer comes here, several per minute while a person types: draw again only when the messages or
    // the open cards changed, and then give the focus and caret back, so the field being typed in is not lost.
    if (before === JSON.stringify([serverErrors, [...open]])) { items.forEach(refreshCard); return unplaced; }
    const at = root && root.contains(document.activeElement) ? document.activeElement : null;
    const where = at && { key: at.closest('.dv-card')?.dataset.key, f: at.dataset.f, opt: at.dataset.opt, k: at.dataset.mapK, v: at.dataset.mapV, from: at.selectionStart, to: at.selectionEnd };
    draw();
    if (where && where.key) {
      const sel = where.f ? `[data-f="${where.f}"]` : where.opt && where.k !== undefined ? `[data-opt="${where.opt}"] [data-map-k="${where.k}"]` : where.opt && where.v !== undefined ? `[data-opt="${where.opt}"] [data-map-v="${where.v}"]` : where.opt ? `[data-opt="${where.opt}"]` : '';
      const again = sel && root.querySelector(`.dv-card[data-key="${where.key}"] ${sel}`);
      if (again) {
        again.focus();
        try { if (where.from !== null && where.from !== undefined) again.setSelectionRange(where.from, where.to); } catch { /* a type without a caret */ }
      }
    }
    return unplaced;
  }
};
