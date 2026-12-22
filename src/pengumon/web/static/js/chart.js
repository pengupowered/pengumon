// Chart.js, the one way in. The library is a classic script (vendor/chart.umd.min.js) that the page loads before the
// modules, and puts `Chart` on the window; modules import it from here instead of reading a global, so a forgotten
// import fails the lint. `makeChart` makes a chart the way every chart of the page is made: it fills the page's own
// size (responsive, no aspect ratio), and it does not animate (the live charts redraw every second). A chart's own
// `options` win, and everything else goes to Chart.js as it is.

export const Chart = globalThis.Chart;

// The options every chart of the page has. A chart whose options are replaced after it was made (`chart.options = ...`) spreads
// these into the new ones too, as `makeChart` does.
export const CHART_BASE = { responsive: true, maintainAspectRatio: false, animation: false };

// Which of an axis's labels to print: all of them while `apart` px stay free between neighbours, else every 2nd, 3rd... counted
// back from the newest, so what is left stays evenly spaced. `labels`: [{ at: its middle, width }], left to right. Returns indexes.
export function roomyLabels(labels, apart = 8) {
  const last = labels.length - 1;
  for (let step = 1; step <= last; step++) {
    const kept = labels.map((_, i) => i).filter((i) => (last - i) % step === 0);
    const fits = kept.every((i, k) => k === 0 || labels[i].at - labels[i].width / 2 - labels[kept[k - 1]].at - labels[kept[k - 1]].width / 2 >= apart);
    if (kept.length > 1 && fits) return kept;
  }
  return last < 0 ? [] : [last];
}

// Every chart's time labels keep apart, whatever the theme's font, the card's width and the numbers on the other axis
// leave them: Chart.js thins labels by their number alone, and two can touch. After the layout, not while an axis is
// built: the layout narrows the axis once more, for its first and last label.
function keepLabelsApart(scale) {
  if (!scale.isHorizontal() || scale.labelRotation || !scale.options.display || !scale.options.ticks.display) return;
  scale.ctx.save();
  scale.ctx.font = Chart.helpers.toFont(scale.options.ticks.font).string;
  const shown = scale.ticks.map((tick, i) => ({ tick, at: scale.getPixelForTick(i), width: scale.ctx.measureText(String(tick.label ?? '')).width })).filter((t) => t.width);
  scale.ctx.restore();
  const kept = roomyLabels(shown);
  if (kept.length < shown.length) scale.ticks = kept.map((i) => shown[i].tick);
}
Chart?.register({ id: 'labelsApart', afterLayout: (chart) => Object.values(chart.scales).forEach(keepLabelsApart) });

export function makeChart(target, { type, data, options = {}, plugins }) {
  return new Chart(target, { type, data, options: { ...CHART_BASE, ...options }, ...(plugins ? { plugins } : {}) });
}
