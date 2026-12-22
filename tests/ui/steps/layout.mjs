// The layout dialog: which cards are shown and in what order; it also checks the effect on the phone tab bar.
import { ALL_VARIANTS } from "../lib.mjs";

export const subject = "dialog:layout";
export const variants = ["full"];

// what the layout dialog changes, read back from the page
const panelShown = (page, id) => page.$eval(`[data-panel=${id}]`, (e) => !e.hidden);
const storedLayout = (page) => page.evaluate(() => localStorage.getItem("pengumon.layout.v1"));

export const steps = [
  ["layout dialog: cards without a device are grayed; a moved and a hidden card survive a reload; Reset restores", async ({ USUAL_PANELS, bare, click, count, dialogKeys, eq, layoutMounted, ok, openLayout, outDir, page, panelOrder, path, waitCount }) => {
    await layoutMounted();
    await dialogKeys("#headerTools [data-action=openLayoutDialog]", "layoutModal");
    eq("usual order", (await panelOrder()).join(), USUAL_PANELS.join());
    await openLayout();
    eq("one row per available panel", await count("#layoutList .lay-row"), bare ? 9 : 12);
    eq("panels without a device are listed apart", await count("#layoutUnavailable .lay-row"), bare ? 3 : 0);
    if (bare) {
      for (const id of ["line", "router", "traffic"]) eq(`${id} is not shown`, await panelShown(page, id), false);
      const reasons = await page.$$eval("#layoutUnavailable .layout-reason", (e) => e.map((x) => x.textContent));
      ok(`the reason says where to fix it, in plain words (${reasons.join(" | ")})`, reasons.length === 3 && reasons.every((t) => /Settings > Devices and services/.test(t) && !/access_line|service_checks|[a-z]+_[a-z]+|no enabled device/.test(t)));
    }
    await click("#layoutList [data-action=movePanel][data-arg=report][data-arg2=up]");
    await click("#layoutList [data-change=togglePanel][data-arg=services]");
    const moved = [...USUAL_PANELS.slice(0, 9), "report", "incidents", "matrix"].join();
    eq("report moved above the incident log", (await panelOrder()).join(), moved);
    eq("host services hidden", await panelShown(page, "services"), false);
    ok("the choice is stored", /"hidden":\["services"\]/.test(await storedLayout(page)));
    await page.reload({ waitUntil: "load" });
    await layoutMounted();
    eq("order after reload", (await panelOrder()).join(), moved);
    eq("hidden after reload", await panelShown(page, "services"), false);
    await openLayout();
    eq("the checkbox shows it", await page.$eval("#layoutList [data-arg=services]", (b) => b.checked), false);
    await page.screenshot({ path: path.join(outDir, "layout.png") });
    // a layout change made in another tab rebuilds the list: the control with focus keeps it
    await page.focus("#layoutList [data-action=movePanel][data-arg=report][data-arg2=down]");
    await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "pengumon.layout.v1" })));
    eq("a change from another tab keeps focus", await page.evaluate(() => { const a = document.activeElement; return `${a.dataset.action}|${a.dataset.arg}|${a.dataset.arg2}`; }), "movePanel|report|down");
    await click("[data-action=resetLayout]");
    eq("order after Reset", (await panelOrder()).join(), USUAL_PANELS.join());
    await click("[data-action=closeModal][data-arg=layoutModal]");
    await click("[data-panel=services] .panel-menu-btn");
    await click("#panelMenu [data-action=hidePanel]");
    eq("hidden from its own menu", await panelShown(page, "services"), false);
    await openLayout();
    await click("[data-action=resetLayout]");
    eq("host services back", await panelShown(page, "services"), true);
    eq("nothing stored", await storedLayout(page), null);
    await click("[data-action=closeModal][data-arg=layoutModal]");
    await waitCount("#hopMatrixBody tr", 5); // the reload built the rows again
  }, { variants: ALL_VARIANTS }],

  ["a fresh install says how to add a router or modem, with a button to the right Settings section; one with a device does not", async ({ bare, click, eq, ok, page, shown, text, until }) => {
    eq("the hint is shown only without a device", await shown("#setupHint"), bare);
    if (!bare) return;
    ok("it names Settings and the device", /No router or modem added yet/.test(await text("#setupHint")));
    await page.focus("#setupHint button");
    await page.keyboard.press("Enter"); // reachable and usable from the keyboard
    await until(() => document.getElementById("settingsModal").classList.contains("active") && document.querySelector("#set-sec-devices"));
    await until(() => document.querySelector("#set-sec-devices").getBoundingClientRect().top < innerHeight / 2);
    await click("#btnSettingsCancel");
    await until(() => !document.getElementById("settingsModal").classList.contains("active"));
  }, { variants: ["full", "bare"] }],

  ["layout on a phone: hiding both cards of a tab removes the tab; Reset brings it back", async ({ bare, click, eq, layoutMounted, openLayout, page, until }) => {
    await page.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true });
    await layoutMounted();
    await until(() => getComputedStyle(document.getElementById("mobileTabs")).display !== "none");
    const tabs = () => page.$$eval("#mobileTabs [role=tab]", (b) => b.filter((x) => !x.hidden).map((x) => x.dataset.arg).join());
    eq("tabs", await tabs(), bare ? "live,network,incidents" : "live,network,line,incidents");
    await openLayout();
    await click("#layoutList [data-change=togglePanel][data-arg=incidents]");
    eq("one card of the tab left: the tab stays", await tabs().then((t) => t.includes("incidents")), true);
    await click("#layoutList [data-change=togglePanel][data-arg=report]");
    eq("still one: the tab stays", await tabs().then((t) => t.includes("incidents")), true);
    await click("#layoutList [data-change=togglePanel][data-arg=heat]");
    eq("both hidden: the tab is gone", await tabs().then((t) => t.includes("incidents")), false);
    await click("[data-action=resetLayout]");
    eq("Reset: the tab is back", await tabs().then((t) => t.includes("incidents")), true);
    await click("[data-action=closeModal][data-arg=layoutModal]");
    await page.setViewport({ width: 1400, height: 1000 });
  }, { variants: ["full", "bare"] }],

  ["card colors: a card takes another theme's colors or its own, its chart follows, and the browser keeps them", async ({ click, eq, layoutMounted, ok, openLayout, outDir, page, path, until }) => {
    const prop = (name) => page.$eval("[data-panel=latency]", (e, n) => getComputedStyle(e).getPropertyValue(n).trim(), name);
    const lineColors = () => page.evaluate(() => Chart.getChart(document.getElementById("latencyChart")).data.datasets.filter((d) => d.pathLabel).map((d) => d.borderColor));
    await layoutMounted();
    const page1 = await prop("--s1");
    await openLayout();
    await page.select("#layColors-latency", "nord");
    await until(() => document.querySelector("[data-panel=latency]").dataset.colors === "nord");
    const nord = await page.evaluate(async () => (await (await fetch("/api/themes")).json()).themes.find((t) => t.id === "nord").theme.tokens);
    const mode = await page.evaluate(() => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")));
    eq("the card has Nord's first series color", await prop("--s1"), nord[mode]["--s1"]);
    ok("the rest of the page keeps its own", await page.$eval("[data-panel=matrix]", (e) => getComputedStyle(e).getPropertyValue("--s1").trim()) === page1);
    // (the live chart draws its lines once the feed's first message and the stored minute are in: wait for them)
    await until(() => document.getElementById("latencyChart") && Chart.getChart(document.getElementById("latencyChart"))?.data.datasets.some((d) => d.pathLabel));
    const lines = await lineColors();
    ok(`the latency chart draws in the card's colors (${lines.join(" ")})`, lines.length > 0 && lines.every((c) => Object.values(nord[mode]).includes(c)));
    // custom: the accent and eight series colors, as color pickers
    await page.select("#layColors-latency", "custom");
    await until(() => document.querySelectorAll('#layoutList input[type=color][data-arg="latency"]').length === 9);
    await page.$eval('#layoutList input[type=color][data-arg="latency"][data-arg2="--s1"]', (e) => { e.value = "#c03aa0"; e.dispatchEvent(new Event("change", { bubbles: true })); });
    await until(() => getComputedStyle(document.querySelector("[data-panel=latency]")).getPropertyValue("--s1").trim() === "#c03aa0");
    await page.screenshot({ path: path.join(outDir, "layout-colors.png") });
    await click("[data-action=closeModal][data-arg=layoutModal]");
    await page.reload({ waitUntil: "load" });
    await layoutMounted();
    await until(() => getComputedStyle(document.querySelector("[data-panel=latency]")).getPropertyValue("--s1").trim() === "#c03aa0");
    ok("kept after a reload", true);
    await until(() => Chart.getChart(document.getElementById("latencyChart"))?.data.datasets.some((d) => d.borderColor === "#c03aa0"));
    ok("and the chart's first line is that color", true);
    // 0.24.0 saved a browser's card colors under `colours`: such a layout keeps them
    await page.evaluate(() => {
      const saved = JSON.parse(localStorage.getItem("pengumon.layout.v1"));
      saved.colours = saved.colors; delete saved.colors;
      localStorage.setItem("pengumon.layout.v1", JSON.stringify(saved));
    });
    await page.reload({ waitUntil: "load" });
    await layoutMounted();
    await until(() => getComputedStyle(document.querySelector("[data-panel=latency]")).getPropertyValue("--s1").trim() === "#c03aa0");
    ok("a layout saved by 0.24.0 keeps its card colors", true);
    await openLayout();
    await page.select("#layColors-latency", "");
    await until(() => !document.querySelector("[data-panel=latency]").dataset.colors);
    eq("page theme again", await prop("--s1"), page1);
    await click("[data-action=closeModal][data-arg=layoutModal]");
  }],

  ["a panel that throws while starting costs its own card only: a short message there, the rest of the page works", async ({ click, eq, layoutMounted, ok, outDir, page, path, until, waitCount }) => {
    // two panels' modules are answered with ones whose mount throws: one card of its own, and one card per device
    const stub = (id, title, tab, extra) => `export default { id: '${id}', title: '${title}', tab: '${tab}', icon: '${id}', ${extra}, mount() { throw new Error('smoke-panel-boom'); } };`;
    const broken = {
      heat: stub("heat", "When it breaks", "incidents", "available: () => true"),
      router: stub("router", "Router", "network", "instances: () => [{ key: 'x' }], available: () => true")
    };
    const served = [];
    const handler = (req) => {
      const hit = /\/panels\/(heat|router)\/panel\.js$/.exec(new URL(req.url()).pathname);
      if (hit) served.push(hit[1]);
      if (hit) req.respond({ status: 200, contentType: "text/javascript", body: broken[hit[1]] });
      else req.continue();
    };
    await page.setRequestInterception(true);
    await page.setCacheEnabled(false); // (the modules of the earlier loads are in the browser's cache, which interception does not see)
    page.on("request", handler);
    try {
      await page.reload({ waitUntil: "load" });
      await layoutMounted();
      eq("the two modules were answered by the step", served.sort().join(), "heat,router");
      await until(() => document.querySelector("[data-panel=heat] .panel-failed") && document.querySelector("[data-panel=router] .panel-failed"));
      for (const id of ["heat", "router"]) {
        eq(`${id}: the words`, await page.$eval(`[data-panel=${id}] .panel-failed`, (e) => e.textContent), "This card failed to load. Reload the page to try again.");
        ok(`${id}: nothing half made shows`, await page.$eval(`[data-panel=${id}] .panel`, (c) => [...c.children].every((e) => e.matches(".panel-h, .panel-failed") || getComputedStyle(e).display === "none")));
        ok(`${id}: its menu still works`, await page.$(`[data-panel=${id}] .panel-menu-btn`) !== null);
      }
      eq("no other card failed", await page.$$eval(".panel-failed", (e) => e.length), 2);
      // what comes after them in the list is there, and live data flows
      await waitCount("#hopMatrixBody tr", 5);
      await until(() => /^Live/.test(document.getElementById("wsText").textContent));
      await until(() => document.querySelector("[data-panel=incidents] .panel-menu-btn") && document.querySelector("[data-panel=report] .panel-b").dataset.summary);
      await page.screenshot({ path: path.join(outDir, "layout-failed-card.png"), fullPage: true });
      await click("[data-panel=services] .panel-menu-btn");
      ok("the menus are set up", await page.$eval("#panelMenu", (e) => getComputedStyle(e).display !== "none"));
      await page.keyboard.press("Escape");
    } finally {
      page.off("request", handler);
      await page.setRequestInterception(false);
      await page.setCacheEnabled(true);
      await page.reload({ waitUntil: "load" });
      await layoutMounted();
    }
  }, { chromiumOnly: "the panel modules are swapped through request interception" }],
];
