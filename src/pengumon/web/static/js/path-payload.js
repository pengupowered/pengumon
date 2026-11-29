// How a list of path hops (the path editor's draft, or a discovery's draft as found) becomes what PUT /api/path takes:
// hops of one run are one node and share a group, UI-only fields are dropped, positions are renumbered. One definition for
// the path editor (dialogs/path-editor/draft.js) and the first-run dialog's "Use this path" (dialogs/access-setup).

import { DEVICE_ROLES } from './roles.js';
import { deviceHost } from './device-text.js';
import { state } from './state.js';

// Fields a draft carries for the screen only; the server does not take them.
export const UI_FIELDS = ['joined', 'added', 'evidence', 'confidence', 'suggested_driver', 'status', 'addressFrom', 'autoLinked', 'moreOpen'];

// An IP literal is probed as it is (its own family); only a host name has a family to pick.
export const isName = (address) => !address.includes(':') && !/^[0-9.]+$/.test(address);
export const familyOf = (h) => (h.address.includes(':') ? 6 : isName(h.address) ? (h.family || 4) : 4);

// Sets `joined` on each hop of a list sorted by position: whether it is one node with the hop before it. Public servers
// without a group are one node on Path health ("internet"), as are those of one group.
export function markJoined(hops) {
  hops.forEach((h, i) => {
    delete h.ignores_ping; // observed, never set (an older export or draft may still carry it)
    const prev = hops[i - 1];
    h.joined = !!prev && (h.category === 'public' && prev.category === 'public'
      ? (h.group || 'internet') === (prev.group || 'internet') : !!h.group && h.group === prev.group);
  });
}

function runs(hops) {
  const out = [];
  hops.forEach((h, i) => {
    const joins = i > 0 && h.joined && hops[i - 1].category === h.category;
    if (joins) out[out.length - 1].push(h); else out.push([h]);
  });
  return out;
}

// Groups from the merged runs: a run of joined hops of one role shares a group (its first existing group name, else
// "internet" for public servers ("internet_v6" for IPv6 ones, Path health's own node) or one made from the first hop's
// id); a lone hop has none, except a public server beside other runs of them: Path health draws every public server
// without a group in one node, so each run of them gets a group of its own.
export function grouped(hops) {
  const used = new Set();
  const out = [];
  const all = runs(hops);
  const publicRuns = all.filter((r) => r[0].category === 'public').length;
  all.forEach((run) => {
    let group = null;
    if (run.length > 1 || (run[0].category === 'public' && publicRuns > 1)) {
      const v6 = run.every((h) => familyOf(h) === 6);
      const base = (run.find((h) => h.group) || {}).group
        || (run[0].category === 'public' ? (v6 ? 'internet_v6' : 'internet') : `${run[0].category}_${run[0].id}`.slice(0, 64));
      group = base;
      for (let k = 2; used.has(group); k++) group = `${base.slice(0, 60)}_${k}`;
      used.add(group);
    }
    run.forEach((h) => out.push({ ...h, group }));
  });
  return out;
}

// The body's `hops` of PUT /api/path from hops that carry `joined` (markJoined).
export function payloadOf(hops) {
  return grouped(hops).map((h, i) => {
    const hop = { ...h, position: i };
    UI_FIELDS.forEach((f) => delete hop[f]);
    if (!DEVICE_ROLES.includes(hop.category)) hop.device_id = null; // a device link means something on a home hop only
    return hop;
  });
}

// A home hop without a device: the one device at its address (the server's match, which resolves names; else a
// device whose URL host is the address as written). Marked so the card says it was linked for you.
export function autoLink(h, match) {
  if (!DEVICE_ROLES.includes(h.category) || h.device_id || h.device_unlinked) return; // "No device" stays no device
  const known = match && state.configuredDevices.some((d) => d.id === match) ? match : null;
  const address = String(h.address || '').toLowerCase().replace(/\.$/, '');
  const at = state.configuredDevices.filter((d) => deviceHost(d) === address);
  const id = known || (at.length === 1 ? at[0].id : null);
  if (id) { h.device_id = id; h.autoLinked = true; }
}
