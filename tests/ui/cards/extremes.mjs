// Data that once broke a card's look, or could: each is one more state the card tests draw, in every theme and width.
// { <panel id>: { <name>: async (load) => view model } }; load(path) imports a module of the dashboard (from static/).
// A card that looked wrong with some data gets that data here, not a new browser step (docs/testing.md, "Card tests").
const errors = async (load, over) => {
  const { default: docsis } = await load("panels/line/docsis.js");
  const { present } = await load("panels/line/model.js");
  const { device, snap } = docsis.sample;
  return present({ readings: docsis.reader(device)({ ...snap, ...over, grades: { ...snap.grades, ...over.grades } }) });
};

export const EXTREMES = {
  incidents: {
    // from June 29: "Jun" would stand on "Jul"
    "half a year whose first month is two days long": async (load) => {
      const { present } = await load("panels/incidents/model.js");
      const now = Date.UTC(2026, 11, 26, 12) / 1000;
      const all = Array.from({ length: 44 }, (_, k) => ({ id: k + 1, title: `Example incident ${k + 1}`, severity: "warning", cause: "line", expected: false, description: "",
        start_time: now - 86400 * 4 * k - 600, end_time: now - 86400 * 4 * k - 480, duration_seconds: 120, loss_seconds: 90 }));
      return present({ all, query: "", pageSize: 10, page: 1, showExpected: true, window: null, totals: null, more: false, loading: false, oldest: null, timelineDays: 180, outages: [], spikes: null }, now * 1000);
    },
  },
  line: {
    // 2026-12-04: the count ran over the tile's name and its status tag
    "a burst of millions of errors": (load) => errors(load, { uncorrectables_recent: 1268769, uncorrectables_total: 1272170, grades: { uncorrectables: "critical" },
      errors_affected_channels: 32, errors_span_mhz: [405, 861], errors_probe_loss: true, errors_note: "1,268,769 uncorrectable codewords in 30 min (42292 a minute)" }),
    // a small share of all codewords is only a warning, and "Degraded" is wider than "Down": the word after the count ran off the card
    "millions of errors that are a small share": (load) => errors(load, { uncorrectables_recent: 1268769, uncorrectables_total: 1272170, grades: { uncorrectables: "warn" },
      errors_affected_channels: 32, errors_span_mhz: [405, 861], errors_note: "1,268,769 uncorrectable codewords in 30 min, 1.2e-05 of all codewords" }),
  },
};
