// The reliability report.

export const subject = "panel:report";
export const variants = ["full"];

export const steps = [
  ["reliability report renders and switches range", async ({ chooseRange, count, eq, ok, page, rangeState, text, until }) => {
    await until(() => /^Last 7 days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    ok("headline", /\d+\.\d\d%/.test(await text("#reportOutput .rep-hero")));
    ok("hop rows", (await count("#reportOutput .rep-hops tbody tr")) >= 3);
    // the seed's network incidents that are drops of the line: the night event (3 drops, down 6 min, 13 min from the first to the last), the
    // gateway drop and the line loss (one drop each); the label is on the night event, and on the line loss too when this runs at night
    const outages = (await text("#reportOutput [data-v=outages]")).trim();
    ok(`the outages next to the incidents (${outages})`, /^3 outages, longest 13 min, fully down 6 min in all, [12] likely maintenance$/.test(outages));
    const hops = await page.$$eval("#reportOutput .rep-hops tbody td.lead .primary", (els) => els.slice(0, 3).map((e) => `${e.textContent}|${e.title}`).join(","));
    eq("hops as the rest of the page names them, the configured name on hover", hops,
      "Router|Hop 1: Local Router (LAN),Gateway|Hop 2: ISP Modem / Gateway,Internet|Public: Cloudflare Anycast (1.1.1.1)");
    ok("a bar per day with data", (await count("#reportOutput .days .day")) >= 1);
    ok("today is cut by the range (it ends now): its bar says how much of the day the range holds", /only .+ of this day are in the range/.test(await page.$eval("#reportOutput .days .day:last-child", (e) => e.dataset.tip)));
    ok("the bars are what was lost per day, with the worst day named", /Lost per day/i.test(await text("#reportOutput .rep-days")) && /Worst (day|week): |No probe lost/.test(await text("#reportOutput .rep-days .rep-note")));
    const causes = await page.$$eval("#reportOutput .causes li span:first-child", (els) => els.map((e) => e.textContent));
    ok(`causes in words, not classifier codes: ${causes}`, causes.length > 0 && causes.every((c) => !/_/.test(c) && !/^unknown outage$/.test(c)));
    eq("the control offers 7, 30, 90 days and All", (await rangeState("#reportRangeButtons")).words.join(","), "Last 7 days,Last 30 days,Last 90 days,All · 180 d");
    await chooseRange("#reportRangeButtons", "30d");
    await until(() => /^Last 30 days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    eq("active", (await rangeState("#reportRangeButtons")).value, "30d");
  }],

  ["a hop that ignores ping is listed as such in Every hop, not with the availability of its unanswered pings", async ({ eq, page, until }) => {
    await until(() => /^Last \d+ days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    await page.evaluate(() => { document.querySelector("#reportOutput .rep-hops-box").open = true; });
    await page.evaluate(() => {
      window.__smokeMutate = (d) => d.targets.forEach((t) => {
        if (t.target_id === "local_router") Object.assign(t, { status: "down", last_ms: null, recent_latencies: Array(30).fill(null), loss_pct: 100, loss_recent_pct: 100, ignores_ping: true });
      });
    });
    await until(() => [...document.querySelectorAll("#reportOutput .rep-hops tbody tr")].some((r) => /No ping answer/.test(r.textContent)));
    eq("the open table stays open when its rows change", await page.$eval("#reportOutput .rep-hops-box", (d) => d.open), true);
    const rows = await page.$$eval("#reportOutput .rep-hops tbody tr", (rs) => rs.map((r) => [...r.cells].map((c) => c.textContent.trim()).join("|")));
    eq("the router's row", rows.filter((r) => /No ping answer/.test(r)).join(), "Router|No ping answer|–");
    await page.evaluate(() => { window.__smokeMutate = null; });
    await until(() => ![...document.querySelectorAll("#reportOutput .rep-hops tbody tr")].some((r) => /No ping answer/.test(r.textContent)));
  }],

  ["every range draws the report (a bar per day to 30 days, a bar per week past it, bars wide enough to see), on a desktop, a phone and in every theme", async ({ atEveryRange, chooseRange, eq, everyLook, noSideways, ok, openPanel, page, phone, rangeState, settled, showCard }) => {
    // (Synthwave draws the card with its own view: columns and a title of its own)
    const BARS = "#reportOutput .days .day, #reportOutput .sw-col";
    const TITLE = "#reportOutput .rep-days h3, #reportOutput .sw-days .sw-t";
    const WANT = { "7d": [7, 8, "day"], "30d": [30, 31, "day"], "90d": [13, 15, "week"], all: [26, 28, "week"] };
    const check = (where) => async (id) => {
      const what = `${where} ${id}`;
      const [lo, hi, unit] = WANT[id];
      try {
        await page.waitForFunction((n, sel) => document.querySelectorAll(sel).length >= n, { timeout: 15000 }, lo, BARS);
      } catch (e) {
        const seen = await page.evaluate((b, t) => ({ bars: document.querySelectorAll(b).length, title: document.querySelector(t)?.textContent, summary: document.getElementById("reportOutput").dataset.summary, chosen: document.querySelector("#reportRangeButtons select")?.value }), BARS, TITLE);
        throw new Error(`${what}: waited for ${lo} bars, the card shows ${JSON.stringify(seen)}`);
      }
      const bars = await page.$$eval(BARS, (b) => b.map((x) => ({ w: x.getBoundingClientRect().width, tip: x.dataset.tip || x.title })));
      ok(`${what}: ${bars.length} bars (${lo}-${hi})`, bars.length >= lo && bars.length <= hi);
      // (the first and last bar hold only the hours the window reaches: narrower by design, a sliver an hour or two in)
      const whole = Math.min(...bars.slice(1, -1).map((b) => b.w));
      ok(`${what}: the whole days' or weeks' bars are at least 2 px wide (${whole.toFixed(1)})`, whole >= 2);
      ok(`${what}: the title says ${unit}s (${await page.$eval(TITLE, (e) => e.textContent)})`, new RegExp(`Lost per ${unit}`).test(await page.$eval(TITLE, (e) => e.textContent)));
      if (unit === "week") ok(`${what}: a bar's tip names its week (${bars[1].tip})`, bars.every((b) => /^week of [A-Z][a-z]{2} \d{1,2} · /.test(b.tip)));
      ok(`${what}: nothing sticks out sideways`, await noSideways());
    };
    await showCard("report");
    eq("7 d to All", (await rangeState("#reportRangeButtons")).ids.join(), "7d,30d,90d,all");
    await atEveryRange("#reportRangeButtons", "#reportOutput", async (id) => { await check("desktop")(id); });
    await everyLook(async (look) => {
      await showCard("report");
      for (const id of ["30d", "all"]) {
        await chooseRange("#reportRangeButtons", id);
        await settled();
        await check(look)(id);
      }
    });
    await phone(async () => {
      await openPanel("report", "incidents");
      await atEveryRange("#reportRangeButtons", "#reportOutput", async (id) => { await check("phone")(id); });
    });
  }, { variants: ["longhistory"] }],

  ["latency spikes per day: a row of bars in the report's cells, adding up to the count, with the average per day, at 7 d and 30 d; one /api/report request per range change", async ({ chooseRange, count, eq, forgetRequests, ok, page, requestsTo, settled, showCard, text, until }) => {
    await showCard("report");
    await chooseRange("#reportRangeButtons", "7d"); // (the step before leaves 30 d)
    await settled();
    await until(() => /^Last 7 days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    const row = async () => page.evaluate(() => ({
      title: document.querySelector("#reportOutput [data-v=spikesTitle]")?.textContent,
      avg: document.querySelector("#reportOutput [data-v=spikesAvg]")?.textContent,
      tips: [...document.querySelectorAll("#reportOutput .rep-sp .sp-day")].map((b) => b.dataset.tip),
      lost: document.querySelectorAll("#reportOutput .days .day").length }));
    const sum = (r) => r.tips.reduce((a, t) => a + Number(/ · (\d+) spikes?/.exec(t)[1]), 0);
    await until(() => document.querySelector("#reportOutput [data-v=spikesAvg]"));
    const week = await row();
    eq("the row's title", week.title, "Latency spikes per day");
    // (the report lists the days that have probes: the seed's probes cover the last two hours, so the night before has no cell here and its two spikes are in the average only)
    eq("the average is the 5 counted spikes (the busy-line one left out) over 7 days", week.avg, "avg 0.7/day");
    ok(`the bars hold the spikes of the days listed (${sum(week)} of 5)`, sum(week) >= 3 && sum(week) <= 5);
    eq("a bar in each of the cells of the lost-per-day bars above it", week.tips.length, week.lost);
    ok("the first and last cell are cut by the window, and the tip says so", /of this day are in the range/.test(week.tips[week.tips.length - 1]));
    forgetRequests();
    await chooseRange("#reportRangeButtons", "30d");
    await settled();
    await until(() => /^Last 30 days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    eq("one report request for the range", requestsTo(/^\/api\/report\?/).length, 1);
    eq("and none for the spikes: the report carries them", requestsTo(/latency-spikes/).length, 0);
    const month = await row();
    eq("30 days: the same 5 over 30 days, a bar for each cell above", `${month.avg}|${month.tips.length}`, `avg 0.2/day|${month.lost}`);
    await chooseRange("#reportRangeButtons", "7d");
    await settled();
  }],

  ["latency spikes per week past 31 days: the row follows the bars of what was lost (a bar a week), the average is still per day, in every theme and on a phone", async ({ chooseRange, eq, everyLook, noSideways, ok, openPanel, page, phone, settled, showCard, until }) => {
    const row = () => page.evaluate(() => ({ title: document.querySelector("#reportOutput [data-v=spikesTitle]")?.textContent, avg: document.querySelector("#reportOutput [data-v=spikesAvg]")?.textContent,
      tips: [...document.querySelectorAll("#reportOutput .rep-sp .sp-day")].map((b) => b.dataset.tip), widths: [...document.querySelectorAll("#reportOutput .rep-sp .sp-day")].map((b) => b.getBoundingClientRect().width),
      lost: document.querySelectorAll("#reportOutput .days .day, #reportOutput .sw-col").length }));
    const check = (where) => async (id) => {
      await until(() => document.querySelector("#reportOutput .rep-sp .sp-day"));
      const r = await row();
      const unit = id === "90d" || id === "all" ? "week" : "day";
      eq(`${where} ${id}: the title`, r.title, `Latency spikes per ${unit}`);
      eq(`${where} ${id}: a bar for each cell of the bars above (${r.tips.length})`, r.tips.length, r.lost);
      const total = r.tips.reduce((a, t) => a + Number(/ · (\d+) spikes?/.exec(t)[1]), 0);
      const days = { "30d": 30, "90d": 90, all: 180 }[id];
      // the bars add up to the count the report itself gives (every day of the long history has probes)
      const said = await page.evaluate(async (d) => (await (await fetch(`/api/report?days=${d}`)).json()).latency_spikes.count, days);
      eq(`${where} ${id}: the bars add up to the report's count`, total, said);
      eq(`${where} ${id}: the average is the count over the days (${total} in ${days})`, r.avg, `avg ${(total / days).toFixed(1)}/day`);
      ok(`${where} ${id}: the whole cells are at least 2 px wide (${Math.min(...r.widths.slice(1, -1)).toFixed(1)})`, Math.min(...r.widths.slice(1, -1)) >= 2);
      ok(`${where} ${id}: nothing sticks out sideways`, await noSideways());
    };
    await showCard("report");
    for (const id of ["30d", "90d", "all"]) { await chooseRange("#reportRangeButtons", id); await settled(); await check("desktop")(id); }
    ok("a week's tip names the week", (await row()).tips.every((t) => /^week of [A-Z][a-z]{2} \d{1,2} · /.test(t)));
    await everyLook(async (look) => {
      await showCard("report");
      for (const id of ["30d", "all"]) { await chooseRange("#reportRangeButtons", id); await settled(); await check(look || "default")(id); }
    });
    await phone(async () => {
      await openPanel("report", "incidents");
      for (const id of ["30d", "all"]) { await chooseRange("#reportRangeButtons", id); await settled(); await check("phone")(id); }
    });
  }, { variants: ["longhistory"] }],

  ["the worst day is named with the weekday of its date, whatever zone this browser is in (PENGUMON_TEST_TZ)", async ({ eq, moduleUrl, page, until }) => {
    await until(() => /^Last \d+ days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    const got = await page.evaluate(async (url) => {
      const { present } = await import(url);
      const report = await (await fetch("/api/report?days=7")).json();
      // fourteen dates over a month end, every weekday twice (the seeded database holds only today's)
      const days = Array.from({ length: 14 }, (_, i) => new Date(Date.UTC(2026, 10, 27 + i)).toISOString().slice(0, 10));
      Object.assign(report, { days: 14 });
      Object.assign(report.availability, { days, partial: null, hours: null, latency_spikes: null });
      const ctx = { targets: report.availability.hops.map((h) => ({ id: h.target_id, category: "public" })), labels: {}, quiet: new Set() };
      const expected = (d) => new Date(`${d}T12:00:00Z`).toLocaleDateString([], { weekday: "short", timeZone: "UTC" });
      return days.map((d, i) => {
        const copy = structuredClone(report);
        copy.availability.hops.forEach((h) => { h.per_day = days.map((_, j) => (j === i ? 90 : 100)); });
        const note = present(copy, ctx).lost.note;
        return { d, note, want: `Worst day: ${expected(d)} ${d}, ` };
      });
    }, await moduleUrl("../panels/report/model.js"));
    eq("fourteen days", got.length, 14);
    eq("every day's name in the note is its own weekday", JSON.stringify(got.filter((g) => !g.note.startsWith(g.want)).map((g) => `${g.d}: ${g.note}`)), "[]");
  }],
  ["the outage line: \"longest\" next to \"fully down\", and an outage under half a minute is \"under 1 min\", never \"0 min\"", async ({ eq, moduleUrl, page, until }) => {
    await until(() => /^Last \d+ days:/.test(document.getElementById("reportOutput").dataset.summary ?? ""));
    const got = await page.evaluate(async (url) => {
      const { present } = await import(url);
      const report = await (await fetch("/api/report?days=7")).json();
      const ctx = { targets: report.availability.hops.map((h) => ({ id: h.target_id, category: "public" })), labels: {}, quiet: new Set() };
      const line = (o) => present({ ...report, incidents: { ...report.incidents, outages: o } }, ctx).incidents.sub;
      return [
        line({ count: 1, down_minutes: 0, longest_minutes: 0.3, maintenance: 1 }),
        line({ count: 2, down_minutes: 0.2, longest_minutes: 0.7, maintenance: 0 }),
        line({ count: 8, down_minutes: 6, longest_minutes: 180, maintenance: 0 }),
        line({ count: 0, down_minutes: 0, longest_minutes: 0, maintenance: 0 })
      ];
    }, await moduleUrl("../panels/report/model.js"));
    eq("short, sub-minute, long and none", JSON.stringify(got), JSON.stringify([
      "1 outage, longest under 1 min, never fully down, 1 likely maintenance",
      "2 outages, longest 1 min, fully down under 1 min in all",
      "8 outages, longest 3h 00m, fully down 6 min in all",
      "No outages"
    ]));
  }],
];
