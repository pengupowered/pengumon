// Alerts: desktop notifications and sound when the verdict changes (the `diagnosis` topic), and their dialog. Kept
// in this browser (localStorage pengumon_notify / pengumon_sound).

import { registerActions } from '../../js/dispatch.js';
import { bus } from '../../js/bus.js';
import { keepKeyboard, openModal } from '../../js/modal.js';
import { setBadge } from '../../js/dom.js';
import { refreshSettingsValues, saveSettingValues } from '../../js/settings-values.js';
import { request as apiRequest } from '../../js/api.js';

// localStorage can throw (site data blocked, some embedded views): the choices then last for the page only
const store = {
  get(key) { try { return localStorage.getItem(key); } catch (_) { return null; } },
  set(key, value) { try { localStorage.setItem(key, String(value)); } catch (_) { /* kept for this page only */ } }
};
let notificationsEnabled = (store.get('pengumon_notify') === 'true');
let audioAlertsEnabled = (store.get('pengumon_sound') === 'true');
let previousDiagnosisStatus = null;

// Which changes raise an alert (this browser only). All on by default, which is what the dialog did before it had a choice.
const ALERT_KINDS = { down: 'pengumon_alert_down', degraded: 'pengumon_alert_degraded', recovered: 'pengumon_alert_recovered' };
const alertOn = (kind) => store.get(ALERT_KINDS[kind]) !== 'false';
// The kind of alert a change of verdict is, or null for a change that never alerted (and still does not).
function alertKind(status, previous) {
  if (status === 'down' || status === 'degraded') return status;
  return status === 'healthy' && (previous === 'degraded' || previous === 'down') ? 'recovered' : null;
}

// The header button: opens the dialog, where permission, the pop-up switch, sound and the alert kinds live.
export function toggleNotifications() {
  openModal('alertsModal');
  updateAlertModalUI();
  loadServerChannels();
}

// The channels the server sends alerts to (ntfy, webhooks): names, formats and hosts only, never a URL or a secret.
// Each opening asks again; only the latest answer is shown (an earlier, slower one arriving after it is dropped,
// which used to leave the dialog showing what the server said before).
let channelsRequest = 0;
async function loadServerChannels() {
  const list = document.getElementById('alChannels');
  const text = document.getElementById('alChannelsText');
  const button = document.getElementById('btnServerTest');
  if (!list || !text || !button) return;
  const request = ++channelsRequest;
  let channels = null;
  let newDevices = null;
  try {
    const res = await apiRequest('/api/notifications');
    if (res.ok) {
      const body = res.data;
      channels = body.channels || [];
      newDevices = body.new_devices || null;
    }
  } catch (_) { /* shown as "could not be read" below */ }
  if (request !== channelsRequest) return; // a newer opening asked since
  showNewDevices(newDevices);
  list.replaceChildren();
  button.hidden = !channels || channels.length === 0;
  document.getElementById('alServerResult').textContent = '';
  if (channels === null) { text.textContent = 'The server channels could not be read.'; return; }
  text.textContent = channels.length ? 'Sent by the server, to everyone who listens, whatever this browser is set to.'
    : 'No ntfy topic or webhook is set up yet: add one in Settings > Alerts.';
  for (const c of channels) {
    const li = document.createElement('li');
    const name = document.createElement('b');
    name.textContent = c.name;
    li.append(name, document.createTextNode(` ${c.kind === 'ntfy' ? 'ntfy' : `webhook, ${c.format}`}${c.host ? `, ${c.host}` : ''}`));
    list.append(li);
  }
}

// The New devices block (clients/seen.py): shown when a router lists its clients; its two switches are the settings
// alerts.new_devices.enabled and .follow_quiet_hours, saved to the server like the Settings page saves them.
function showNewDevices(info) {
  const section = document.getElementById('alNewDevices');
  if (!section) return;
  section.hidden = !info || !info.available;
  if (section.hidden) return;
  document.getElementById('alNewOn').checked = !!info.enabled;
  document.getElementById('alNewQuiet').checked = !!info.follow_quiet_hours;
  document.getElementById('alNewResult').textContent = '';
  document.getElementById('alNewDetails').textContent = info.details === 'full'
    ? 'Sent to the server channels above, with full details: name, maker, address, IP, band and node.'
    : 'Sent to the server channels above with the maker and the last 4 characters of the address only (Settings > Privacy, and a password under Settings > Sign-in).';
}

async function setNewDeviceAlerts(el) {
  const out = document.getElementById('alNewResult');
  const request = channelsRequest; // (the sequence guard: a reopening while saving shows what the server then says)
  el.disabled = true;
  out.textContent = 'Saving…';
  try {
    const res = await saveSettingValues({ [`alerts.new_devices.${el.dataset.arg}`]: el.checked });
    if (!res.ok) throw new Error(String(res.status));
    if (request === channelsRequest) out.textContent = 'Saved.';
    refreshSettingsValues();
  } catch (e) {
    el.checked = !el.checked;
    if (request === channelsRequest) out.textContent = `Not saved (${e.message === 'Failed to fetch' ? 'no answer' : e.message}).`;
  } finally {
    el.disabled = false;
  }
}

// "Send a test": one message through every server channel, and what each one answered.
async function sendServerTest() {
  const button = document.getElementById('btnServerTest');
  const out = document.getElementById('alServerResult');
  button.disabled = true;
  out.textContent = 'Sending…';
  try {
    const res = await apiRequest('/api/notifications/test', { method: 'POST' });
    const body = res.ok ? res.data : null;
    out.textContent = body ? body.channels.map((c) => `${c.name}: ${c.ok ? 'delivered' : `not delivered, ${c.detail || 'the reason is unknown'}`}`).join('; ')
      : `The test could not be sent (${res.status}).`;
  } catch (_) {
    out.textContent = 'The test could not be sent.';
  } finally {
    button.disabled = false;
  }
}

// The pop-up switch (shown once the browser allows notifications).
function setNotificationsEnabled(on) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  notificationsEnabled = on;
  store.set('pengumon_notify', on);
  updateNotifyButton();
  updateAlertModalUI();
  if (on) {
    new Notification("Pengumon Network Alerts Active", {
      body: "You will be alerted when network outages, jitter, or packet loss occur.",
      icon: "/static/icons/app-192.png"
    });
  }
}

function updateAlertModalUI() {
  const badge = document.getElementById('notifStatusBadge');
  const reqBtn = document.getElementById('btnRequestNotif');
  const soundBtn = document.getElementById('btnToggleSound');

  if (soundBtn) soundBtn.checked = audioAlertsEnabled;
  Object.keys(ALERT_KINDS).forEach((kind) => {
    const box = document.getElementById(`alert${kind[0].toUpperCase()}${kind.slice(1)}`);
    if (box) box.checked = alertOn(kind);
  });

  // Browsers allow notifications only in a secure context (HTTPS, or localhost): over plain HTTP from another machine
  // Chrome denies the permission without asking, so say so instead of offering a button that cannot work.
  const buttons = document.getElementById('notifButtons');
  const help = document.getElementById('notifHelpText');
  if (buttons) buttons.hidden = !window.isSecureContext;
  if (!window.isSecureContext) {
    if (badge) setBadge(badge, 'warn', 'Needs HTTPS');
    const pop = document.getElementById('notifSwitch');
    if (pop) pop.hidden = true;
    if (help) help.textContent = 'Browser notifications need HTTPS or the same machine (http://localhost). This page is served over plain HTTP, so the browser will not allow them. The sound below works here; to be told on your phone or elsewhere, set up ntfy or a webhook (Settings > Alerts).';
    return;
  }
  if (!("Notification" in window)) {
    if (badge) setBadge(badge, 'crit', 'Not available here');
    if (reqBtn) reqBtn.disabled = true;
    return;
  }

  const pop = document.getElementById('notifSwitch');
  if (pop) {
    pop.hidden = Notification.permission !== 'granted';
    pop.querySelector('input').checked = notificationsEnabled;
  }
  if (Notification.permission === 'granted') {
    if (badge) setBadge(badge, notificationsEnabled ? 'good' : 'unknown', notificationsEnabled ? 'On' : 'Off');
    if (reqBtn) { reqBtn.textContent = 'Notifications allowed'; reqBtn.disabled = true; }
  } else if (Notification.permission === 'denied') {
    if (badge) setBadge(badge, 'warn', 'Blocked');
    if (reqBtn) { reqBtn.textContent = 'Blocked in the browser settings'; reqBtn.disabled = true; }
  } else {
    if (badge) setBadge(badge, 'warn', 'Needs permission');
    if (reqBtn) { reqBtn.textContent = 'Allow notifications'; reqBtn.disabled = false; }
  }
}

// A sentence in the dialog's own note, where the person is looking (not a browser alert box).
function explain(text) {
  const help = document.getElementById('notifHelpText');
  if (help) help.textContent = text;
}

function requestDesktopPermission() {
  if (!("Notification" in window)) {
    explain('This browser has no desktop notifications. The sound below works here.');
    return;
  }

  Notification.requestPermission().then(permission => {
    updateAlertModalUI();
    if (permission === 'granted') {
      notificationsEnabled = true;
      store.set('pengumon_notify', true);
      updateNotifyButton();
      sendTestNotification();
    } else if (permission === 'denied') {
      explain('Notifications are blocked for this address. Open the site settings (the icon left of the address in the browser), set Notifications to Allow, then press Test.');
    }
  });
}

function setAlertOption(kind, on) {
  if (!ALERT_KINDS[kind]) return;
  store.set(ALERT_KINDS[kind], on);
}

export function toggleSoundAlerts() {
  audioAlertsEnabled = !audioAlertsEnabled;
  store.set('pengumon_sound', audioAlertsEnabled);
  updateAlertModalUI();
  updateNotifyButton();
  if (audioAlertsEnabled) {
    playAlertSound('healthy', true);
  }
}

let lastNotificationTime = 0;

function sendTestNotification() {
  if ("Notification" in window && Notification.permission === "granted") {
    try {
      const notif = new Notification("Pengumon test alert", {
        body: "Test alert triggered! Status alerts replace each other smoothly in Windows.",
        icon: "/static/icons/app-192.png",
        tag: "pengumon-status",
        renotify: true
      });
      setTimeout(() => {
        try { notif.close(); } catch (_) {}
      }, 8000);
    } catch (e) {
      console.warn('Notification test error:', e);
    }
  } else {
    explain('Desktop notifications are not allowed yet. Press Allow notifications above, or use the sound.');
  }
}

function checkNotificationTrigger(diagnosis) {
  if (!previousDiagnosisStatus) {
    previousDiagnosisStatus = diagnosis.status;
    return;
  }

  if (diagnosis.status !== previousDiagnosisStatus) {
    const now = Date.now();
    const kind = alertKind(diagnosis.status, previousDiagnosisStatus);
    if (kind && !alertOn(kind)) { // switched off in the dialog: neither pop-up nor tone
      previousDiagnosisStatus = diagnosis.status;
      return;
    }

    // 1. Play Audio Alarm if enabled
    if (audioAlertsEnabled) {
      playAlertSound(diagnosis.status);
    }

    // 2. Send Desktop Notification if enabled
    if (notificationsEnabled && "Notification" in window && Notification.permission === "granted") {
      // Prevent spam on rapid bouncing: only send if status is 'down', a recovery (the last pop-up would say the line is
      // down for good otherwise) or > 12s since last update
      if (diagnosis.status === 'down' || kind === 'recovered' || (now - lastNotificationTime) > 12000) {
        lastNotificationTime = now;
        
        let title = '';
        let body = '';

        if (diagnosis.status === 'down') {
          title = `Network outage: ${diagnosis.title}`;
          body = diagnosis.description;
        } else if (diagnosis.status === 'degraded') {
          title = `Network degraded: ${diagnosis.title}`;
          body = diagnosis.description;
        } else if (diagnosis.status === 'healthy' && (previousDiagnosisStatus === 'degraded' || previousDiagnosisStatus === 'down')) {
          title = 'Network restored: healthy';
          body = "All network hops, gateway links, and DNS resolvers have recovered.";
        }

        if (title) {
          try {
            // Using tag 'pengumon-status' replaces the existing notification card in Windows
            // rather than stacking dozens of separate cards overnight
            const notif = new Notification(title, {
              body: body,
              icon: "/static/icons/app-192.png",
              tag: "pengumon-status",
              renotify: true
            });

            // Auto-close notification after 8 seconds so it doesn't stay pinned
            setTimeout(() => {
              try { notif.close(); } catch (_) {}
            }, 8000);
          } catch (e) {
            console.warn('Error displaying notification:', e);
          }
        }
      }
    }
    previousDiagnosisStatus = diagnosis.status;
  }
}

// One context for the page's life (browsers allow only a few live ones), woken up whenever a tone is due: one made without a
// recent click starts suspended, so the first click anywhere makes it too.
let audio = null;
function audioContext() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  if (!audio || audio.state === 'closed') audio = new Ctx();
  if (audio.state === 'suspended') audio.resume().catch(() => {});
  return audio;
}
document.addEventListener('pointerdown', () => { if (audioAlertsEnabled) audioContext(); }, { once: true });

export function playAlertSound(type, isTest = false) {

  if (!audioAlertsEnabled && !isTest) return;
  try {
    const ctx = audioContext();
    if (!ctx) return;

    if (type === 'down') {
      // Urgent double descending pulse
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sawtooth';
      osc.frequency.setValueAtTime(800, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(350, ctx.currentTime + 0.35);
      gain.gain.setValueAtTime(0.25, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.35);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.35);
    } else if (type === 'degraded') {
      // Warning chime (587Hz)
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(587.33, ctx.currentTime);
      gain.gain.setValueAtTime(0.2, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.3);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.3);
    } else if (type === 'healthy') {
      // Pleasant recovery chord (C5 -> E5 -> G5)
      [523.25, 659.25, 783.99].forEach((freq, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, ctx.currentTime + (i * 0.09));
        gain.gain.setValueAtTime(0.12, ctx.currentTime + (i * 0.09));
        gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + (i * 0.09) + 0.35);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + (i * 0.09));
        osc.stop(ctx.currentTime + (i * 0.09) + 0.35);
      });
    }
  } catch (e) {
    console.warn('Web Audio error:', e);
  }
}

function updateNotifyButton() {
  const btn = document.getElementById('btnNotify');
  if (!btn) return;
  const isWebActive = (notificationsEnabled && "Notification" in window && Notification.permission === "granted");
  const isAnyActive = (isWebActive || audioAlertsEnabled);

  const parts = [];
  if (isWebActive) parts.push('Popup');
  if (audioAlertsEnabled) parts.push('Audio');
  btn.classList.toggle('is-on', isAnyActive);
  btn.title = isAnyActive ? `Alerts: on (${parts.join('+')})` : 'Alerts: off';
  btn.setAttribute('aria-label', btn.title);
}

// The actions this module's markup names (see dispatch.js).
registerActions('click', {
  toggleNotifications: () => toggleNotifications(),
  toggleNotificationsEnabled: (el) => setNotificationsEnabled(el.checked),
  requestDesktopPermission: () => requestDesktopPermission(),
  sendTestNotification: () => sendTestNotification(),
  sendServerTest: () => sendServerTest(),
  toggleSoundAlerts: () => toggleSoundAlerts(),
  playAlertSound: (el) => playAlertSound(el.dataset.arg, el.dataset.arg2 === 'true')
});
registerActions('change', {
  setAlertOption: (el) => setAlertOption(el.dataset.arg, el.checked),
  setNewDeviceAlerts: (el) => setNewDeviceAlerts(el)
});

updateNotifyButton();
bus.subscribe('diagnosis', checkNotificationTrigger, { every: true }); // an outage is told when nobody looks at the page
keepKeyboard(document.getElementById('alertsModal'), '.modal-t');
