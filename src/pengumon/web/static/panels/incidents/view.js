// Incidents card, the standard view: the 7-day timeline (a lane per cause, a bar per incident), the bar naming the time
// another panel picked, and the table of incidents (one line each), drawn from model.js's view model. Rows are keyed by
// incident: a row is drawn again only when its incident changed; the timeline is written only when it changed and the bar
// that had the keyboard focus gets it back. docs/themes.md, "Drawing a card"; a theme's own view of this card gets these
// parts as ctx.std.parts.

import { kit } from '../../js/cards.js';
import { numText } from '../../js/escape.js';

const { el, escapeHtml: esc, icon, mark } = kit;

// ---------- the timeline ----------

// The hairlines between the days of the window, at the local midnights inside it (fractions of the lane).
const cutsStyle = (cuts) => (cuts.length
  ? 'background-image:' + cuts.map(() => 'linear-gradient(var(--tl-cut,var(--line)),var(--tl-cut,var(--line)))').join(',')
    + ';background-position:' + cuts.map((c) => `${(c * 100).toFixed(3)}% 0`).join(',')
    + ';background-size:var(--tl-cut-w,1px) 100%;background-repeat:no-repeat' // a theme may set --tl-cut and --tl-cut-w
  : '');

function timelineMarkup(t) {
  const span = (value) => `${value.toFixed(2)}%`;
  return t.lanes.map((lane) => `<div class="tl-lane" data-item="lane-${esc(lane.key)}"><span class="tl-l" data-v="lane">${esc(lane.word)}</span><div class="tl-track" style="${cutsStyle(t.cuts)}">${lane.bars.map((b) => `<button type="button" class="tl-bar st-${b.level}${b.expected ? ' exp' : ''}${b.ongoing ? ' ongoing' : ''}"`
    + ` style="left:${span(b.left)};width:${span(b.width)}" data-item="bar-${numText(b.id)}" data-v="tip" data-action="inspectIncident" data-arg="${numText(b.id)}" data-tip="${esc(b.tip)}" aria-label="${esc(b.aria)}"></button>`).join('')}</div></div>`).join('')
    + `<div class="tl-axis"><span></span><div data-v="days">${t.days.map((d) => `<span data-at="${d.at}" style="--at:${(d.at * 100).toFixed(3)}%">${esc(d.label)}</span>`).join('')}</div></div>`
    + `<div class="tl-now" style="--now:${t.now.toFixed(4)}"></div>`
    + (t.window ? `<div class="tl-win" style="--a:${t.window.from.toFixed(4)};--b:${t.window.to.toFixed(4)}" aria-hidden="true"></div>` : '');
}

// The label at the window's start belongs to a day or month the window only begins: when the next label is closer than its
// width (a phone's lane is about 250 px, and a label is 30 or more), it would be written over, so it is left out. This
// needs the drawn widths, so it is the view's: it measures after drawing, and again when the lane changes width.
function dropCrowdedFirst(box) {
  const labels = [...box.querySelectorAll('[data-v=days] span')];
  if (labels.length > 1 && labels[0].dataset.at === '0' && labels[0].getBoundingClientRect().right > labels[1].getBoundingClientRect().left) labels[0].remove();
}

// The timeline in its box (a part: another view can put it in a box of its own).
function timeline(box) {
  let last = null;
  let width = -1;
  const draw = () => {
    box.hidden = !last;
    if (!last) return;
    const had = document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.item : null;
    kit.html(box, timelineMarkup(last));
    dropCrowdedFirst(box);
    width = box.clientWidth;
    if (had && !box.contains(document.activeElement)) box.querySelector(`[data-item="${had}"]`)?.focus({ preventScroll: true });
  };
  const watch = typeof ResizeObserver === 'function' ? new ResizeObserver(() => { if (last && box.clientWidth !== width) draw(); }) : null;
  watch?.observe(box);
  return {
    update(vm) {
      last = vm.timeline;
      draw();
    },
    unmount() { watch?.disconnect(); }
  };
}

// ---------- the latency spikes and brief losses ----------

// The block between the timeline and the list: how many brief latency spikes and brief losses the range had (none of them an
// incident), today's count, where most were, and a bar per local day (the first and last cut by the range are narrower).
// One line each; two that have nothing share one sentence. It opens nothing.
const lineMarkup = (s, key, item) => (s.quiet ? `<p class="sp-line" data-v="${key}">${esc(s.summary)}</p>`
  : `<div class="sp-row" data-kind="${key}"><div class="sp-text"><span class="sp-t" data-v="${key}Title">${esc(s.title)}</span><span class="sp-n" data-v="${key}">${esc(s.summary)}</span>`
    + (s.where ? `<span class="sp-w" data-v="${key}Where">${esc(s.where)}</span>` : '') + '</div>'
    + `<div class="sp-days" style="${esc(s.style)}" role="img" aria-label="${esc(s.aria)}">${s.bars.map((b) => `<div class="sp-day${b.partial ? ' partial' : ''}${b.count ? '' : ' none'}" data-item="${item}-${esc(b.id)}" data-v="tip" aria-label="${esc(b.tip)}" data-tip="${esc(b.tip)}"><i style="height:${b.height.toFixed(0)}%"></i></div>`).join('')}</div></div>`);

function spikes(box) {
  return {
    update(vm) {
      const s = vm.spikes;
      const b = vm.brief;
      box.hidden = !s && !b;
      if (box.hidden) return;
      const sig = JSON.stringify([s, b]);
      if (box.dataset.sig === sig) return;
      box.dataset.sig = sig;
      const quiet = (!s || s.quiet) && (!b || b.quiet);
      box.classList.toggle('quiet', quiet);
      kit.html(box, s && b && quiet ? '<p class="sp-line" data-v="spikes">No latency spikes or brief losses in this range</p>'
        : (s ? lineMarkup(s, 'spikes', 'spike') : '') + (b ? lineMarkup(b, 'brief', 'brief') : ''));
    },
    unmount() {}
  };
}

// ---------- the times that repeat ----------

const button = (a, cls, v) => `<button type="button" class="btn sm${cls}" data-v="${v}" data-action="${a.action}"${a.arg ? ` data-arg="${esc(a.arg)}"` : ''}`;
const repeatMarkup = (r) => `<div class="rep" data-item="repeat-${esc(r.id)}">${icon('refresh')}<div class="rep-txt"><span><b data-v="repeat">${esc(r.lead)}</b> <span data-v="repeatText">${esc(r.text)}</span></span>`
  + `<span class="rep-sub" data-v="repeatSub">${esc(r.sub)}</span><span class="rep-act">${r.show ? `${button(r.show, ' outline', 'repeatShow')}>${esc(r.show.label)}</button>` : ''}`
  + `${button(r.hide, '', 'repeatHide')} data-needs-edit>${esc(r.hide.label)}</button></span></div></div>`;

// The note above the list: a time at which loss keeps coming back, each with Show (its incidents) and Hide, and one line for
// the hidden ones.
function repeats(box) {
  return {
    update(vm) {
      const r = vm.repeats;
      box.hidden = !r;
      if (!r) return;
      const sig = JSON.stringify(r);
      if (box.dataset.sig === sig) return;
      box.dataset.sig = sig;
      kit.html(box, r.items.map(repeatMarkup).join('')
        + (r.hidden ? `<p class="rep-hidden"><span data-v="repeatsHidden">${esc(r.hidden.text)}</span>${button(r.hidden.show, '', 'repeatsUnhide')} data-needs-edit>${esc(r.hidden.show.label)}</button></p>` : ''));
    },
    unmount() {}
  };
}

// ---------- the table ----------

// One incident's row: the title is the row's button (so the keyboard reaches it), a click anywhere on the row does the same.
// An outage of 2 or more drops is a row of its own whose button lists or hides its drops (aria-expanded); its drops follow it as
// incident rows (`drop`: a little in from the left).
function row(r) {
  const outage = r.kind === 'outage';
  const tr = el('tr', `row-click incident-row${r.expected ? ' expected' : ''}${outage ? ' outage-row' : ''}${r.kind === 'drop' ? ' drop-row' : ''}`);
  tr.dataset.action = r.open.action;
  tr.dataset.arg = r.open.arg;
  const tag = r.repeats ? `<span class="chip maint" data-v="repeats" title="${esc(r.repeats.title)}">${icon('refresh')}${esc(r.repeats.text)}</span>` : '';
  const title = outage
    ? `<button type="button" class="primary outage-toggle" data-v="title" data-action="${r.toggle.action}" data-arg="${esc(r.toggle.arg)}" aria-expanded="${r.toggle.expanded}" aria-label="${esc(r.toggle.label)}" title="${esc(r.toggle.label)}">${icon('chevron')}<span>${esc(r.title)}</span></button>`
    : `<button type="button" class="primary" data-v="title" data-action="${r.open.action}" data-arg="${esc(r.open.arg)}" title="${esc(r.open.label)}">${esc(r.title)}</button>`;
  const lead = (tag ? `<span class="inc-lead">${title}${tag}</span>` : title) + (outage
    ? `<span class="inc-sub"><span data-v="summary">${esc(r.summary)}</span>`
      + (r.state ? ` <span class="inc-state" data-v="state">${esc(r.state)}</span>` : '')
      + (r.maintenance ? ` <span class="chip maint" data-v="maintenance" title="${esc(r.maintenance.title)}">${esc(r.maintenance.text)}</span>` : '') + '</span>' : '');
  tr.innerHTML = `
    <td class="lead">${lead}</td>
    <td class="aside"><span class="badge st-${r.status.level}${r.status.quiet ? ' quiet' : ''}" data-v="status" data-st="${r.status.level}">${icon(r.status.icon)}${esc(r.status.word)}</span></td>
    <td class="num" data-l=""><span class="when" data-v="when" title="${esc(r.when.title)}">${esc(r.when.text)}</span></td>
    <td class="num r"><span class="dur${r.duration.lost ? ' lost' : ''}" data-v="duration"${r.duration.title ? ` title="${esc(r.duration.title)}"` : ''}>${esc(r.duration.text)}</span></td>
    <td class="hide-narrow"><span class="chip" data-v="cause">${esc(r.cause)}</span></td>
    <td class="r hide-narrow go" aria-hidden="true">${icon('right')}</td>`;
  return tr;
}

// A row is drawn again when it changed; its drops are rows of their own, so they are not part of an outage row's signature.
const rowSig = (r) => JSON.stringify(r.kind === 'outage' ? { ...r, drops: undefined } : r);

// The rows of the table body, or the sentence that says why there are none (a part: another view can draw them into a
// table body of its own).
function rows(tbody) {
  return {
    update(vm) {
      const l = vm.list;
      if (!l.rows.length) {
        const sentence = `<tr><td colspan="6"><div class="empty" data-v="empty">${icon(l.empty.icon)}<div><b>${esc(l.empty.head)}</b>${esc(l.empty.text)}</div></div></td></tr>`;
        if (tbody.dataset.empty !== sentence) { tbody.dataset.empty = sentence; tbody.innerHTML = sentence; }
        return;
      }
      delete tbody.dataset.empty;
      [...tbody.children].filter((c) => c.dataset.item === undefined).forEach((c) => c.remove()); // the empty sentence
      kit.list(tbody, l.rows, { key: (r) => r.id, render: row, sig: rowSig });
    },
    unmount() {}
  };
}

// The bar naming the time another panel picked.
function windowBar(bar) {
  const label = mark(bar.querySelector('[data-f=label]'), 'windowLabel');
  const found = mark(bar.querySelector('[data-f=found]'), 'windowFound');
  return {
    update(vm) {
      bar.hidden = !vm.window;
      if (!vm.window) return;
      kit.text(label, vm.window.label);
      kit.text(found, vm.window.found);
    },
    unmount() {}
  };
}

export const parts = { timeline, spikes, repeats, rows, row, windowBar };

export default {
  parts,
  mount(root) {
    const pieces = [timeline(root.querySelector('#incidentTimeline, .tl')), spikes(root.querySelector('#incidentSpikes, .inc-spikes')), repeats(root.querySelector('#incidentRepeats, .inc-repeats')), windowBar(root.querySelector('#incidentWindow, .inc-window')), rows(root.querySelector('#incidentsBody, .inc-list tbody'))];
    return {
      update(vm, prev) { pieces.forEach((p) => p.update(vm, prev)); },
      unmount() { pieces.forEach((p) => p.unmount()); }
    };
  }
};
