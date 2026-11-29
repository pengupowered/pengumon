// Chart.js, the one way in. The library is a classic script (vendor/chart.umd.min.js) that the page loads before the
// modules, and puts `Chart` on the window; modules import it from here instead of reading a global, so a forgotten
// import fails the lint. `makeChart` makes a chart the way every chart of the page is made: it fills the page's own
// size (responsive, no aspect ratio), and it does not animate (the live charts redraw every second). A chart's own
// `options` win, and everything else goes to Chart.js as it is.

export const Chart = globalThis.Chart;

// The options every chart of the page has. A chart whose options are replaced after it was made (`chart.options = ...`) spreads
// these into the new ones too, as `makeChart` does.
export const CHART_BASE = { responsive: true, maintainAspectRatio: false, animation: false };

export function makeChart(target, { type, data, options = {}, plugins }) {
  return new Chart(target, { type, data, options: { ...CHART_BASE, ...options }, ...(plugins ? { plugins } : {}) });
}
