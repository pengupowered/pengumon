// The chart of the number of clients over time (Local network modal): bands or mesh nodes, stacked.

import { series } from '../../js/chart-theme.js';
import { makeChart } from '../../js/chart.js';
import { axisLabel, allStoredWords, distinctTickIndexes, retentionDays } from '../../js/ranges.js';
import { localFormat } from '../../js/clock.js';
import { formatDuration } from '../../js/format.js';
import { make, options, view } from './clients-view.js';

const color = (i) => series(i);

// An axis label by the span drawn (All starts at the oldest stored count, so its kind is that span's, not the retention's).
function timeLabel(ts, seconds) {
  if (seconds > 604800) return axisLabel(ts * 1000, seconds);
  const hm = localFormat(ts * 1000, { hour: '2-digit', minute: '2-digit' });
  return seconds > 86400 ? `${localFormat(ts * 1000, { weekday: 'short' })} ${hm}` : hm;
}

function seriesFor(history) {
  const points = history.points;
  const series = (label, pick) => ({ label, data: points.map(pick) });
  if (view.chartMode === 'node' && history.nodes.length) {
    return history.nodes.map(n => series(n.label, p => p.by_node[n.id] ?? 0));
  }
  const bands = [...new Set(points.flatMap(p => Object.keys(p.by_band)))].sort().reverse(); // 5 GHz first
  const all = [...bands.map(b => series(b, p => p.by_band[b] ?? 0)), series('Wired', p => p.wired)];
  const used = all.filter(set => set.data.some(v => v > 0)); // a band with no client in the range is not drawn
  return used.length ? used : all.slice(-1);
}

export function renderChart() {
  const history = view.history;
  if (!history) return;
  if (view.chartMode === 'node' && !history.nodes.length) view.chartMode = 'band';
  const note = document.getElementById('clientsChartNote');
  const pts = history.points;
  const drawn = pts.length > 1 ? pts[pts.length - 1].ts - pts[0].ts : 0;
  const all = !!options().find((o) => o.seconds === view.rangeSeconds && o.all);
  note.textContent = pts.length
    ? `${all ? `${allStoredWords(retentionDays('router'), view.since)} · ` : ''}One point per ${formatDuration(history.bucket_seconds)} (mean of the readings in it)`
    : 'No client counts stored for this range yet.';
  const sets = seriesFor(history);
  const legend = document.getElementById('clientsLegend');
  legend.replaceChildren();
  sets.forEach((set, i) => {
    const item = legend.appendChild(make('span'));
    item.appendChild(make('i', null, 'key')).style.setProperty('--c', `var(--s${(i % 4) + 1})`);
    item.append(set.label);
  });
  const datasets = sets.map((s, i) => ({
    ...s,
    borderColor: color(i),
    backgroundColor: `${color(i)}b0`,
    fill: true,
    pointRadius: 0,
    borderWidth: 1.5,
    tension: 0.2
  }));
  const data = { labels: pts.map(p => timeLabel(p.ts, drawn)), datasets };
  if (view.chart) {
    view.chart.data = data;
    view.chart.update();
    return;
  }
  view.chart = makeChart(document.getElementById('clientsChart'), {
    type: 'line',
    data,
    options: {
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 8, maxRotation: 0, font: { size: 10 } },
        // no label twice in a row (many points share a date or a month)
        afterBuildTicks: (scale) => { const t = distinctTickIndexes(scale.chart.data.labels, scale.options.ticks.maxTicksLimit); if (t) scale.ticks = t; } },
        y: { stacked: true, min: 0, grid: {}, ticks: { precision: 0, font: { size: 10 }, maxTicksLimit: 5 } }
      },
      plugins: { legend: { display: false } }
    }
  });
}

// The range changed or its answer failed: the chart must not go on showing the previous range under the new one's name, so it is
// emptied, with the reason in the note.
export function clearChart(note) {
  view.history = null;
  if (view.chart) {
    view.chart.data = { labels: [], datasets: [] };
    view.chart.update();
  }
  document.getElementById('clientsLegend').replaceChildren();
  document.getElementById('clientsChartNote').textContent = note;
}

// Chart.js keeps the colors it resolved when a chart was made, so a theme change draws the chart again.
document.addEventListener('themechange', () => {
  if (!view.chart) return;
  view.chart.destroy();
  view.chart = null;
  renderChart();
});
