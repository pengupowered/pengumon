// The path editor's draft: the hops being edited, the state around them, and the rules that turn them into what is
// applied (runs, groups, the payload). Draws nothing but the note line.

import { icon } from '../../js/dom.js';
import { slug } from '../../js/format.js';
import { autoLink, familyOf, isName, markJoined, payloadOf } from '../../js/path-payload.js';
import { probeKey } from './probe.js';

export { autoLink, familyOf, isName }; // the shared rules (js/path-payload.js), under the names the editor's files import

export const $ = (id) => document.getElementById(id);

// The editor's state, one object so that every module of this folder shares it (a module cannot assign another's `let`).
export const pe = {
  draft: null, // {base, hops, source: 'live' | 'discovery' | 'import' | 'version', notes, revision}
  removed: [], // [{hop, index, live, deleteHistory}]
  liveHops: new Map(), // id -> the hop as it is live (GET /api/path), to tell a hop probed now from a new or changed one
  tests: new Map(), // hop id -> its last test result, as markup
  picking: new Set(), // hop ids whose device chooser is open
  addressing: null, // the hop id whose address is being replaced
  live: new Map(), // target id -> the live topic's target (prober statistics)
  preview: null, // {id, state, elapsed, hops: {id: result}, addresses: {id: address}}
  unsubscribe: null,
  deviceWatch: new Map(), // device id -> unsubscribe from its readings (js/device-feed.js), while the editor is open
  applying: false,
  leaveArmed: false,
  opener: null, // what had the focus when the editor opened: it gets it back on closing
  pendingReplace: null // the load that waits for "Replace the draft" (confirmReplaceDraft)
};

export function note(level, html) {
  $('pathEditorNote').innerHTML = html ? `<div class="result st-${level}">${icon(level === 'good' ? 'ok' : level === 'crit' ? 'down' : level === 'warn' ? 'warn' : 'unknown')}<span>${html}</span></div>` : '';
}

// ---------- the draft ----------
// Makes `hops` (of `source`) the draft; the caller draws it. `matches`: the server's device matches (GET /api/path).
export function startDraft(path, hops, source, { notes = [], matches = {}, revision = null } = {}) {
  pe.draft = { base: path.revision, source, notes, revision, hops: hops.slice().sort((a, b) => a.position - b.position).map((h) => ({ ...h })) };
  markJoined(pe.draft.hops);
  pe.liveHops = new Map(path.hops.map((h) => [h.id, h]));
  pe.removed = [];
  pe.tests = new Map();
  pe.picking = new Set();
  pe.addressing = null;
  if (source === 'import' || source === 'version') { // the live hops the draft leaves out: removed, with an undo each
    const kept = new Set(pe.draft.hops.map((h) => h.id));
    path.hops.filter((h) => !kept.has(h.id)).forEach((h) => pe.removed.push({ hop: { ...h, joined: false }, index: h.position, live: true, deleteHistory: false }));
  }
  pe.draft.start = JSON.stringify(payload()); // before the automatic links, so a linked-for-you draft counts as changed
  pe.draft.hops.forEach((h) => autoLink(h, matches[h.id]));
  // What Cancel compares with: the automatic links are not the owner's edits. A draft that is not the live path
  // (Rediscover, a version, a file) is not what is applied, so it always counts as changed (null).
  pe.draft.opened = source === 'live' ? JSON.stringify(payload()) : null;
  pe.draft.loaded = JSON.stringify(payload()); // what the draft was when loaded: edits are the difference from it
}

// Whether the owner edited the draft since it was loaded (an unsaved draft that is replaced asks first).
export function edited() {
  return !!pe.draft && JSON.stringify(payload()) !== pe.draft.loaded;
}

// What Path health draws as one node (panels/diagnosis, path.js pathNodes): every hop of your network, every hop of
// the line, and provider hops or public servers merged in the editor (Merge / Split). DNS lookups and other targets
// are no stage of the path: a node each, drawn apart.
export const MERGEABLE = ['isp', 'public'];
export const ONE_NODE = ['local', 'gateway'];
export function chainRuns(hops) {
  const out = [];
  hops.forEach((h, i) => {
    const prev = hops[i - 1];
    const joins = !!prev && prev.category === h.category && (ONE_NODE.includes(h.category) || (MERGEABLE.includes(h.category) && h.joined));
    if (joins) out[out.length - 1].push(h); else out.push([h]);
  });
  return out;
}

export function payload() {
  return payloadOf(pe.draft.hops);
}

export function freshId(category, address) {
  const taken = new Set([...pe.draft.hops, ...pe.removed.map((r) => r.hop)].map((h) => h.id));
  const base = `${category}_${slug(address) || 'hop'}`.slice(0, 56);
  let id = base;
  for (let k = 2; taken.has(id); k++) id = `${base}_${k}`;
  return id;
}

export const hopById = (id) => pe.draft.hops.find((h) => h.id === id);

// The live hop the prober measures this draft hop as: the same id at the same address and family, else any live hop at
// that address and family (a draft from discovery or a file may name it otherwise); null for a hop not probed yet.
export function liveTwin(h) {
  const same = (o) => o && o.address === h.address && familyOf(o) === familyOf(h) && probeKey(o) === probeKey(h) && o.enabled !== false && pe.live.has(o.id);
  const was = pe.liveHops.get(h.id);
  if (same(was)) return was.id;
  const other = [...pe.liveHops.values()].find(same);
  return other ? other.id : null;
}
export const probedLive = (h) => liveTwin(h) !== null;

// Whether the draft differs from what the editor opened with (a device linked for you does not count).
export function changed() {
  return !!pe.draft && (pe.draft.opened === null || JSON.stringify(payload()) !== pe.draft.opened);
}
