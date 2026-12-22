// Hop details starts folded: its header with one line that sums the table up, so a hop in trouble is named while the table is
// closed. Show opens it; the choice is kept per browser (a convenience, so failures are ignored). A folded table is not
// on screen, so js/cards.js does not redraw it with every message.

import { registerActions } from '../../js/dispatch.js';
import { setClass, setText } from '../../js/dom.js';
import { plural } from '../../js/format.js';

const KEY = 'pengumon.hops';
const $ = (id) => document.getElementById(id);

// {text, level} of the view model's rows (model.js present): what does not answer first, then what loses probes with the worst of
// them. A hop that never answers ping (level unknown) is not in trouble; it is only said.
export function summary(rows) {
  const down = rows.filter((r) => r.loss.level === 'crit');
  const losing = rows.filter((r) => r.loss.level === 'warn');
  const quiet = rows.filter((r) => r.loss.level === 'unknown').length;
  const all = plural(rows.length, 'target');
  if (down.length) {
    const more = losing.length ? `, ${losing.length} losing probes` : '';
    return { text: `${all} · ${down.length} down: ${down[0].label}${down.length > 1 ? ` and ${down.length - 1} more` : ''}${more}`, level: 'crit' };
  }
  if (losing.length) {
    const worst = losing.reduce((a, b) => (b.loss.pct > a.loss.pct ? b : a));
    return { text: `${all} · ${losing.length} losing probes${losing.length > 1 ? ', worst' : ':'} ${worst.label} at ${worst.loss.pct}%`, level: 'warn' };
  }
  return { text: `${all} · ${quiet ? `no loss, ${quiet} without a ping answer` : 'all answering, no loss'}`, level: 'good' };
}

export function showSummary(rows) {
  const node = $('hopsSummary');
  if (!node || !rows.length) return;
  const s = summary(rows);
  setText(node, s.text);
  setClass(node, `panel-m${s.level === 'good' ? '' : ` hops-${s.level}`}`);
}

function setOpen(open) {
  const button = $('hopsToggle');
  if (!button) return;
  $('hopsBody').hidden = !open;
  button.closest('.panel').classList.toggle('folded', !open);
  button.setAttribute('aria-expanded', String(open));
  button.setAttribute('aria-label', `${open ? 'Hide' : 'Show'} the table of every hop`);
  setText(button.querySelector('span'), open ? 'Hide' : 'Show');
}

export function mountFold() {
  let open = false;
  try { open = localStorage.getItem(KEY) === 'open'; } catch { /* storage blocked */ }
  setOpen(open);
}

registerActions('click', {
  toggleHops: () => {
    const open = $('hopsBody').hidden;
    setOpen(open);
    try { localStorage.setItem(KEY, open ? 'open' : 'closed'); } catch { /* storage blocked */ }
  }
});
