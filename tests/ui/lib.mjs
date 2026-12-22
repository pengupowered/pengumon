// The shared half of the browser smoke test: every helper a step uses that knows Pengumon's page, on top of those that do not
// (the browser, the waits, the checks: kit/browser.mjs). Defined once.
// smoke.mjs (the runner) calls createContext() and hands the result to each step as its only argument; the step files
// in steps/ destructure what they need from it. A step file never declares a helper of its own at the top level (the
// guard in kit/guards.mjs fails the run if two files do, or if one shadows a name of this file or the kit): a helper two files need
// belongs in this file.
import fs from "node:fs";
import path from "node:path";
import { CLOCK_OFFSET_MS, shiftDate } from "./clock.mjs"; // (first: Node's own Date is shifted from here on)
import { openBrowser } from "./kit/browser.mjs";

export const LINE = "[data-panel=line] .panel[data-device=modem]";
export const ROUTER = "[data-panel=router] .panel[data-device=router]";
export const USUAL_PANELS = ["diagnosis", "latency", "line", "speed", "router", "traffic", "services", "strips", "heat", "incidents", "report", "matrix"];
export const PHONE = { width: 390, height: 844, isMobile: true, hasTouch: true };
export const DESKTOP = { width: 1400, height: 1000 };
export const ALL_VARIANTS = ["full", "bare", "tworouters", "unknownline"];
// The host name the browser opens the app by (test_ui_smoke.py BROWSER_HOST), mapped to 127.0.0.1 below. Not a local name
// on purpose: a page on 127.0.0.1 or localhost is a secure context, where the Clipboard API, notifications and downloads
// work, which hides what fails for a person who opens http://homeserver:8000 from another machine.
export const BROWSER_HOST = "pengumon-test";
// The same address on 127.0.0.1, for requests made by node itself (a step's fetch), which cannot resolve BROWSER_HOST.
export const loopback = (url) => url.replace(BROWSER_HOST, "127.0.0.1");
export const SHOTS = process.env.PENGUMON_SMOKE_SHOTS === "1";
// The hours on the clock in the `days` days up to the end of the current hour (the loss heatmap's window), in the server's
// zone (TZ, which Node has too: UTC in the test image, a clock run's own zone in scripts/test-clock.sh): 24 a day, one fewer
// when the clocks went back in them (that hour's cell holds both), one more when they went forward (the skipped hour's cell).
export const clockHours = (days, now = Date.now()) => {
  const end = (Math.floor(now / 3600000) + 1) * 3600000;
  return days * 24 + (new Date(end - days * 86400000).getTimezoneOffset() - new Date(end).getTimezoneOffset()) / 60;
};
// The kinds of label a time axis has at each range of the range control (js/ranges.js): a clock time up to a day, date and clock to a
// week, dates to 90 days, months beyond. A chart may use a coarser kind (its own words); labelKind() names what a label is.
export const RANGE_AXIS = { live: ["clock"], "15m": ["clock"], "1h": ["clock"], "24h": ["clock"], "7d": ["datetime", "date"], "30d": ["date"], "90d": ["date"], all: ["month"] };
export const labelKind = (t) => (/^\d{1,2}:\d{2}(:\d{2})?( ?[AP]M)?$/.test(t) ? "clock" : /^[A-Z][a-z]{2},? \d{4}$/.test(t) ? "month" : /^[A-Z][a-z]{2},? \d{1,2}$/.test(t) ? "date"
  : /^([A-Z][a-z]{2},? (\d{1,2},? )?)?\d{1,2}:\d{2}/.test(t) ? "datetime" : "other");

// The bus step subscribes a function that throws on purpose; the bus logs it (and must go on), as the layout step's panel
// that fails to start. The second: the states
// steps refuse the socket on purpose.
const KNOWN_CONSOLE_ERRORS = [/^bus: subscriber of "targets" threw: smoke-boom$/, /^WebSocket connection to .*\/ws-dead.* failed/,
  /^The theme's effect could not be started: smoke-effect-boom$/, // (the effects step makes an effect throw on purpose)
  /^Panel "(heat|router)" failed to start/];

export async function createContext({ base, outDir, variant }) {
  // PENGUMON_BROWSER=firefox: Firefox over WebDriver BiDi (see docs/testing.md); the default is Chromium over CDP.
  const firefox = process.env.PENGUMON_BROWSER === "firefox";
  const kit = await openBrowser({
    base, outDir, host: BROWSER_HOST, viewport: DESKTOP, firefox, args: process.env.PENGUMON_BROWSER_ARGS, knownErrors: KNOWN_CONSOLE_ERRORS,
    firefoxNoise: [/ws-dead/], // (the socket the states steps refuse on purpose; Chromium reports it in the console only)
    firefoxPrefs: { "ui.prefersReducedMotion": 1 }, // no endless animations (see MOTION below); no Firefox step tests motion
    // With a fake clock (clock.mjs) every page's Date reads it from its first script on, also in the contexts a step opens.
    everyPage: async (p) => { if (CLOCK_OFFSET_MS) await p.evaluateOnNewDocument(shiftDate, CLOCK_OFFSET_MS); },
  });
  const { page, stats, sleep, until, frames, answered, click, waitText, eq, ok, snap, signInWith, runStep } = kit;
  // The page runs with reduced motion unless a step asks for motion (motion() below): its endless animations (the pulsing
  // status dots, the flowing wire dashes, loading shimmers) otherwise repaint every frame for the whole run, and with no
  // GPU in the container that was most of the suite's CPU (2026-11-21: the slice full-1/4 took 161 CPU-seconds with them).
  // Every page.emulateMediaFeatures() call keeps it, unless the call names prefers-reduced-motion itself.
  if (!firefox) {
    const emulate = page.emulateMediaFeatures.bind(page);
    page.emulateMediaFeatures = (features = []) =>
      emulate(features.some((f) => f.name === "prefers-reduced-motion") ? features : [...features, { name: "prefers-reduced-motion", value: "reduce" }]);
    await page.emulateMediaFeatures([]);
  }
  if (!SHOTS) { // pictures are for people: without PENGUMON_SMOKE_SHOTS=1 nobody sees them (the folder goes with the container)
    const picture = page.screenshot.bind(page);
    page.screenshot = async (opts = {}) => (opts.path ? null : picture(opts));
  }
  // Hop details starts folded, and many steps read its rows: it is opened for them unless a step chose for itself or asks for
  // the page as a new browser gets it (steps/matrix.mjs, smoke.hopsAsNew).
  await page.evaluateOnNewDocument(() => {
    try {
      if (localStorage.getItem("pengumon.hops") === null && !sessionStorage.getItem("smoke.hopsAsNew")) localStorage.setItem("pengumon.hops", "open");
    } catch { /* a page without storage */ }
  });
  // A WebSocket stand-in passes the real messages through window.__smokeMutate (the states steps set it);
  // sessionStorage.smokeWs=dead makes the page's socket one that never connects.
  await page.evaluateOnNewDocument(() => {
    const Native = window.WebSocket;
    window.__smokeSockets = [];
    window.WebSocket = class extends Native {
      constructor(url, ...rest) {
        super(sessionStorage.getItem("smokeWs") === "dead" ? String(url).replace(/(\?|$)/, "-dead$1") : url, ...rest);
        window.__smokeSockets.push(this);
      }
      set onmessage(fn) {
        // The page asks for a slim stream (?delta=1&slim=1: a target's fixed fields only when they change, live/ws.py), but the
        // steps change those fields in window.__smokeMutate and expect each message to carry them: unless a step opts in
        // (sessionStorage.smokeSlim = "1", then reloads), the fixed fields the server left out are put back here first, from
        // the last message that had them, so the page gets whole targets as a full stream gives them.
        const fixed = new Map();
        const FIXED = ["name", "category", "address", "enabled", "color", "group", "short_label", "ignores_ping", "ipv6_unavailable",
          "probing_unavailable", "probe", "probe_label", "probe_note"];
        super.onmessage = fn && ((ev) => {
          const slim = sessionStorage.getItem("smokeSlim") === "1";
          if (slim && !window.__smokeMutate) return fn(ev);
          try {
            const d = JSON.parse(ev.data);
            if (!slim) {
              (d.targets || []).forEach((t) => {
                if (t.name !== undefined) fixed.set(t.target_id, Object.fromEntries(FIXED.map((k) => [k, t[k]])));
                else Object.assign(t, fixed.get(t.target_id));
              });
            }
            if (window.__smokeMutate) window.__smokeMutate(d);
            return fn({ data: JSON.stringify(d) });
          } catch (e) { return fn(ev); }
        });
      }
      get onmessage() { return super.onmessage; }
    };
  });
  // sessionStorage.smokeFetch = {"METHOD /path": {status, body}}: those calls are answered by the page itself from its first
  // script on (stubFetch below sets it and reloads), e.g. a state the test server is not in; window.__stubbed lists them,
  // and window.__fetched every call of that page load ([key, body]), stubbed or not.
  await page.evaluateOnNewDocument(() => {
    const raw = sessionStorage.getItem("smokeFetch");
    if (!raw) return;
    const stubs = JSON.parse(raw);
    const real = window.fetch.bind(window);
    window.__stubbed = [];
    window.__fetched = [];
    window.fetch = (url, opts = {}) => {
      const key = `${(opts.method || "GET").toUpperCase()} ${new URL(String(url), location.href).pathname}`;
      window.__fetched.push([key, opts.body ?? null]);
      const hit = stubs[key];
      if (!hit) return real(url, opts);
      window.__stubbed.push([key, opts.body ?? null]);
      return Promise.resolve(new Response(JSON.stringify(hit.body), { status: hit.status ?? 200, headers: { "content-type": "application/json" } }));
    };
  });
  // Every request the page sent to the API ("/api/..." with its query), from the last forgetRequests(): the steps that count them.
  let sent = [];
  page.on("request", (r) => { if (/\/api\//.test(r.url())) sent.push(r.url().replace(/^.*\/api/, "/api")); });
  const forgetRequests = () => { sent = []; };
  const requestsTo = (re) => sent.filter((u) => re.test(u));
  // Chromium only (CDP): where downloads go. Firefox saves to its own default folder; no step reads a download from outDir.
  const client = firefox ? null : await page.createCDPSession();
  await client?.send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: path.resolve(outDir) });

  const bare = variant === "bare"; // a run against a config with no devices: no device cards, the rest works
  const report = { perf: null }; // a step may leave a note for the final output

  // ---- waiting and reading ----
  // Waits for `n` more live messages from the server (about one a second); the page's own handler has run by then.
  const nextMessages = (n = 2) => page.evaluate((k) => new Promise((resolve) => {
    const socket = window.__smokeSockets.at(-1);
    let seen = 0;
    socket.addEventListener("message", function counted() {
      if (++seen < k) return;
      socket.removeEventListener("message", counted);
      resolve();
    });
  }), n);
  // Waits until an element has stopped moving (a smooth scroll to it has ended): its top is the same for 8 frames in a row.
  const positionSettled = (sel) => page.evaluate((s) => new Promise((r) => {
    const t0 = performance.now();
    let last = null;
    let same = 0;
    const tick = () => {
      const top = document.querySelector(s)?.getBoundingClientRect().top;
      same = top === last ? same + 1 : 0;
      last = top;
      if (same >= 8 || performance.now() - t0 > 4000) r();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(() => requestAnimationFrame(tick));
  }), sel);
  // SVG elements have no .click(); the topology groups get a real mouse click (hit testing included).
  const clickAt = (sel) => page.click(sel);
  const chartLabels = (id) => page.evaluate((i) => Chart.getChart(document.getElementById(i))?.data.labels.length ?? -1, id);
  const hasChart = (id) => until((i) => !!Chart.getChart(document.getElementById(i)), id);
  const modalOpen = (id) => page.$eval(`#${id}`, (m) => m.classList.contains("active"));

  // Tab (and Shift+Tab) never reaches the page behind an open dialog.
  const tabStaysIn = async (modal) => {
    for (const shift of [false, true]) {
      if (shift) await page.keyboard.down("Shift");
      let outside = 0;
      for (let i = 0; i < 40; i++) {
        await page.keyboard.press("Tab");
        if (!(await page.evaluate((m) => document.getElementById(m).contains(document.activeElement), modal))) outside++;
      }
      if (shift) await page.keyboard.up("Shift");
      eq(`${modal}: ${shift ? "Shift+Tab" : "Tab"} stops outside the dialog`, outside, 0);
    }
  };

  // A dialog's keyboard: it opens with focus inside it, Tab stays in it, Escape closes it even after a click on plain
  // text (focus is then on the body), and focus goes back to the control that opened it.
  const dialogKeys = async (opener, modal) => {
    await page.$eval(opener, (e) => e.focus());
    await click(opener);
    await until((m) => document.getElementById(m).classList.contains("active"), modal);
    await until((m) => document.getElementById(m).contains(document.activeElement), modal);
    await tabStaysIn(modal);
    await page.click(`#${modal} .modal-t`);
    ok(`${modal}: a click on plain text leaves focus on the page body`, await page.evaluate(() => document.activeElement === document.body));
    await page.keyboard.press("Escape");
    await until((m) => !document.getElementById(m).classList.contains("active"), modal);
    eq(`${modal}: focus is back on its opener`, await page.evaluate((o) => document.activeElement === document.querySelector(o), opener), true);
  };

  // ---- the range control (js/ranges.js): a native <select> inside a host element ----
  // chooseRange(host, id) picks an option the way a person does (the select's input and change events fire); rangeState(host)
  // is what the control shows: its value, the ids and words of its options, and the words of the one chosen.
  // (a card draws its control when its data has come: after a reload, or a switch to a phone's tab, that is a moment later, and
  // the longer the app takes to answer, the longer; so both wait for the control to be there, as a person does)
  const rangeControl = (host) => until((h) => !!document.querySelector(`${h} select`), host);
  const chooseRange = async (host, id) => { await rangeControl(host); return page.select(`${host} select`, id); };
  const rangeState = async (host) => { await rangeControl(host); return page.$eval(`${host} select`, (s) => ({ value: s.value, ids: [...s.options].map((o) => o.value), words: [...s.options].map((o) => o.textContent), shown: s.selectedOptions[0]?.textContent ?? "" })); };

  // ---- charts at every range ----
  // Waits for the answer of the range just chosen to arrive and be drawn: what a person waits for after choosing a range.
  // (the page's live socket never lets the network go idle, so: a moment for the page to ask, the requests it asked for answered, a moment to draw)
  const settled = async () => { await frames(2); await answered(); await frames(3); };

  // What a Chart.js chart shows: the labels of its x axis ticks, the narrowest space between two of them in px
  // (null: the axis prints none), its datasets (name, number of points with a value) and its width.
  const chartAxis = (canvas) => page.evaluate((sel) => {
    const c = Chart.getChart(document.querySelector(sel));
    if (!c) return null;
    const has = (v) => v !== null && v !== undefined && !(typeof v === "object" && (v.y === null || v.y === undefined));
    const x = c.scales.x, pen = document.createElement("canvas").getContext("2d");
    pen.font = Chart.helpers.toFont(x.options.ticks.font).string;
    const spots = (x.ticks || []).map((t, k) => ({ at: x.getPixelForTick(k), half: pen.measureText(String(t.label)).width / 2 })).filter((t) => t.half);
    const gap = !x.options.ticks.display ? null : x.labelRotation ? NaN : Math.min(...spots.slice(1).map((t, k) => t.at - t.half - spots[k].at - spots[k].half));
    return { gap, labels: (x.ticks || []).map((t) => String(t.label)).filter((l) => l !== ""), // (a tick left blank because it repeats the one before is not shown)
      count: c.data.labels ? c.data.labels.length : 0, width: c.width,
      sets: c.data.datasets.map((d) => ({ label: String(d.label), n: (d.data || []).filter(has).length })) };
  }, canvas);
  const noSideways = () => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1);
  // The first and last tick labels are of the kinds the range has (RANGE_AXIS); `kinds` overrides for a chart with its own words.
  const axisOk = (what, id, snap, kinds = RANGE_AXIS[id]) => {
    ok(`${what}: the axis has labels (${snap.labels.join(" | ")})`, snap.labels.length >= 2);
    // (js/chart.js leaves 8 px; NaN: slanted labels, which no chart has)
    if (snap.gap !== null) ok(`${what}: its labels keep apart (${Math.round(snap.gap)} px: ${snap.labels.join(" | ")})`, snap.gap >= 7.9);
    for (const l of [snap.labels[0], snap.labels[snap.labels.length - 1]]) ok(`${what}: "${l}" is one of ${kinds.join("/")}`, kinds.includes(labelKind(l)));
  };
  // Every range of the control at `host`, in turn (Live too when it has one, unless `skip`): choose it, wait for the page to be quiet, and
  // hand the chart at `canvas` to check(id, snapshot). Leaves the control on its last range.
  const atEveryRange = async (host, canvas, check, { skip = [], pause = 0 } = {}) => {
    const { ids } = await rangeState(host);
    for (const id of ids.filter((i) => !skip.includes(i))) {
      await chooseRange(host, id);
      await settled();
      if (pause) await sleep(pause);
      await check(id, await chartAxis(canvas));
    }
    return ids;
  };
  // On a phone a panel is on one of the tabs (#live, #network, #incidents, #line): opens the tab and brings the panel on screen.
  const openPanel = async (panel, tab) => {
    await page.evaluate((t) => { location.hash = `#${t}`; }, tab);
    await until((p) => !document.querySelector(`[data-panel=${p}]`).hidden, panel);
    await showCard(panel);
  };
  // What is wrong with each of these cards as it is drawn now, by the card tests' own checks (kit/check.mjs): "panel: problem".
  const CHECKS = fs.readFileSync(new URL("./kit/check.mjs", import.meta.url), "utf8").replace(/^export /gm, "");
  const dialogProblems = (id) => page.evaluate(`(() => {
    ${CHECKS}
    const box = document.querySelector("#${id} .modal-content");
    return check(box, box);
  })()`);
  const cardProblems = (panels) => page.evaluate(`(() => {
    ${CHECKS}
    return ${JSON.stringify(panels)}.flatMap((id) => [...document.querySelectorAll('[data-panel="' + id + '"] .panel')].flatMap((card) => check(card, card.querySelector(".panel-b")).map((p) => id + ": " + p)));
  })()`);
  // fn(look) once in every theme the page offers ("default" for the standard one), then back on the standard theme.
  const everyLook = async (fn) => {
    const looks = await page.evaluate(() => JSON.parse(document.documentElement.dataset.looks).map((t) => (t.id === document.documentElement.dataset.lookDefault ? "" : t.id)));
    try {
      for (const look of looks) { await pickLook(look); await fn(look || "default"); }
    } finally { await pickLook(""); }
  };

  // ---- the page ----
  const layoutMounted = () => until(() => document.querySelector("[data-panel=report]")?.dataset.layoutHidden !== undefined);
  const openLayout = async () => {
    await click("[data-action=openLayoutDialog]");
    await until(() => document.getElementById("layoutModal").classList.contains("active"));
  };
  const pageReady = () => until((l) => /^Live/.test(document.getElementById("wsText")?.textContent ?? "") && document.querySelector(l), `${LINE} [data-action=openChannelsModal]`);
  // Puppeteer reloads the page when the mobile emulation switches on or off, so dialogs are opened after each switch.
  // `look`: a theme worn meanwhile (WIDE_TYPE, the one whose labels are widest, for a look at the room they have).
  const WIDE_TYPE = "amber-crt";
  const phone = async (fn, look) => {
    await page.setViewport(PHONE);
    try { await pageReady(); if (look) await pickLook(look); await fn(); } finally { await page.setViewport(DESKTOP); await pageReady(); if (look) await pickLook(""); }
  };
  // motion(fn): fn runs with the page's animations on (the runs default to reduced motion, see the browser's launch above)
  const MOTION = { name: "prefers-reduced-motion", value: "no-preference" };
  const motion = async (fn) => {
    await page.emulateMediaFeatures([MOTION]);
    try { await fn(); } finally { await page.emulateMediaFeatures([]); }
  };
  // the page answers these calls itself (see smokeFetch above) from a fresh load on; null: no stubs (and a fresh load)
  const stubFetch = async (stubs) => {
    await page.evaluate((s) => { if (s) sessionStorage.setItem("smokeFetch", JSON.stringify(s)); else sessionStorage.removeItem("smokeFetch"); }, stubs);
    await page.reload({ waitUntil: "load" });
    await waitText("#wsText", /^Live/);
    await layoutMounted();
  };
  // A database younger than its retention: the retention settings say `retention` days (so All asks for that many), but the
  // answers of the history routes hold nothing older than `days` days (the rows are cut from the real answer; a day of
  // Internet use older than that has no stored hours). `youngData(null)` puts the real page back. It works on the open page
  // (no reload); the controls take the new retention at once.
  const youngData = async (days, retention = 365) => {
    await page.evaluate(async (d, r, url) => {
      window.__realFetch = window.__realFetch || window.fetch.bind(window);
      if (d === null) window.fetch = window.__realFetch;
      else {
        const cut = Date.now() / 1000 - d * 86400;
        const json = (body) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
        window.fetch = async (u, ...a) => {
          const res = await window.__realFetch(u, ...a);
          const path = new URL(String(u), location.href).pathname;
          if (!res.ok) return res;
          if (path === "/api/settings/values") {
            const body = await res.json();
            for (const k of Object.keys(body.values)) if (/^database\.(latency|router|mesh|line|traffic|speedtest|incident)_retention_days$/.test(k)) body.values[k] = r;
            return json(body);
          }
          if (path === "/api/oldest") { // (the oldest stored time of each kind: nothing older than `days`)
            const body = await res.json();
            const every = { line: 21600 }; // (the seed's cable line has a reading every 6 hours: the oldest one left is the first on that grid at or after the cut)
            for (const k of Object.keys(body)) if (typeof body[k] === "number" && body[k] < cut) body[k] = every[k] ? body[k] + Math.ceil((cut - body[k]) / every[k]) * every[k] : cut;
            return json(body);
          }
          if (!/^\/api\/(history$|devices\/[^/]+\/(history|clients\/history|channels\/history|traffic(\/clients\/[^/]+)?)$)/.test(path)) return res;
          const body = await res.json();
          if (Array.isArray(body.rows) && body.fields) { const t = body.fields.indexOf("timestamp"); body.rows = body.rows.filter((x) => x[t < 0 ? 0 : t] >= cut); }
          else if (Array.isArray(body.rows)) body.rows = body.rows.filter((x) => x[0] >= cut);
          if (Array.isArray(body.points)) body.points = body.points.filter((p) => p.ts >= cut);
          if (Array.isArray(body.daily)) body.daily = body.daily.map((x) => (x.end <= cut ? { ...x, down: null, up: null, stored: 0 } : x));
          return json(body);
        };
      }
      await (await import(url)).refreshSettingsValues();
    }, days, retention, await moduleUrl("settings-values.js"));
    // The controls that take the new retention read again (settingsvalues, js/ranges.js onRetentionChange); a step that then counts
    // the requests of its own choice waits for those to be answered first, or it counts them too (or its choice is superseded).
    await settled();
  };
  const noSideScroll = (modal) => page.evaluate((id) => { const b = document.querySelector(`#${id} .modal-b`); return b.scrollWidth <= b.clientWidth + 1; }, modal);

  // ---- light or dark, through the header's theme menu (so the charts re-theme as they do for a person) ----
  // pickMode("light" | "dark" | ""): "" is "Like the system"; flipMode: the other one of what shows now.
  const darkNow = () => page.evaluate(() => (document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches));
  const pickInMenu = async (action, arg) => {
    // a window resize closes open menus (chrome.js): one a step caused just before (setViewport) can land right after
    // this press and close the menu again, so a menu that is not open after a moment gets one more press
    await frames(2); // a resize the page was sent has been delivered
    for (let tries = 0; ; tries++) {
      await click("#btnTheme");
      const open = await page.waitForFunction(() => !document.getElementById("themeMenu").hidden, { timeout: 3000 })
        .then(() => true, () => false);
      if (open) break;
      if (tries) { await until(() => !document.getElementById("themeMenu").hidden); break; } // the second press: the usual wait and error
    }
    await click(`#themeMenu [data-action=${action}][data-arg="${arg}"]`);
    await until(() => document.getElementById("themeMenu").hidden);
  };
  const pickMode = (mode) => pickInMenu("pickMode", mode);
  // pickLook(id), "" for the default: done once the theme is on the page (after its stylesheet has loaded)
  const pickLook = async (id) => {
    await pickInMenu("pickLook", id);
    await until((want) => document.documentElement.dataset.look === (want || document.documentElement.dataset.lookDefault), id);
  };
  const flipMode = async () => pickMode((await darkNow()) ? "light" : "dark");
  // null: the system theme
  const systemTheme = await page.evaluate(() => (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  const setTheme = async (t) => {
    const want = t || systemTheme;
    const now = await page.evaluate(() => document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
    if (now !== want) await pickMode(t || "");
    await until((w) => (document.documentElement.dataset.theme || w) === w, want);
  };

  // ---- screenshots ----
  const dialogShot = (name) => page.screenshot({ path: path.join(outDir, `ui-${name}.png`) });
  // a dialog photographed in the current theme, the other one, and a phone width (<name>-dark.png, -light.png, -phone-*.png)
  async function shots(name) {
    if (!SHOTS) return;
    const dark = await page.evaluate(() => document.documentElement.dataset.theme === "dark" || (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches));
    const flip = async () => { await flipMode(); await sleep(400); };
    await snap(`${name}-${dark ? "dark" : "light"}.png`);
    await flip();
    await snap(`${name}-${dark ? "light" : "dark"}.png`);
    await flip();
    const view = page.viewport();
    await page.setViewport({ width: 390, height: 844 });
    await sleep(400);
    await snap(`${name}-phone-${dark ? "dark" : "light"}.png`);
    await page.setViewport(view);
    await sleep(300);
  }

  // ---- incidents ----
  // opens an incident's inspector from the table row (the incident must be on the shown page)
  const inspect = (title) => page.evaluate((t) => {
    [...document.querySelectorAll("#incidentsBody tr")].find((tr) => tr.textContent.includes(t)).querySelector("button[data-action=inspectIncident]").click();
  }, title);
  // opens it the way a row's button does (the delegated action), whatever page the table is on
  const inspectNamed = (title, { suspectLoad = false } = {}) => page.evaluate(async (t, suspect) => {
    const list = await (await fetch("/api/incidents?limit=500&include_expected=true")).json();
    const inc = list.find((i) => i.title === t);
    if (!inc) throw new Error(`no incident titled ${t}`);
    const real = window.fetch;
    if (suspect) {
      window.fetch = async (url, ...rest) => {
        const res = await real(url, ...rest);
        if (!String(url).includes("/inspect")) return res;
        const data = await res.json();
        data.incident.load_pct = 912;
        data.incident.load_suspect = true;
        return new Response(JSON.stringify(data), { status: 200, headers: { "content-type": "application/json" } });
      };
      setTimeout(() => { window.fetch = real; }, 1500);
    }
    const b = document.createElement("button");
    b.dataset.action = "inspectIncident";
    b.dataset.arg = String(inc.id);
    document.body.appendChild(b);
    b.click();
    b.remove();
  }, title, suspectLoad);

  // ---- canvases ----
  const canvasSig = (sel) => page.$eval(sel, (c) => c.dataset.sig ?? "");
  const inkedPixels = (sel) => page.$eval(sel, (c) => {
    const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    let n = 0;
    for (let i = 3; i < d.length; i += 4) if (d[i] > 0) n++;
    return n;
  });
  // the served URL of a dashboard module in js/ (a step imports it inside the page, to use the page's own copy and state)
  const moduleUrl = (name) => page.evaluate((n) => [...document.scripts].find((s) => s.src.endsWith("/js/main.js")).src.replace("main.js", n), name);

  // Hop details is not drawn while it is off screen (js/cards.js, offscreen: 'defer'): a step that waits for what it
  // shows brings it on screen first, as a person scrolls to it.
  const showCard = async (panel) => {
    await page.$eval(`[data-panel=${panel}] .panel-b`, (b) => b.scrollIntoView({ block: "center" }));
    await frames(2);
  };

  // ---- help popovers ----
  const popoverText = () => page.$eval("#helpPopover", (e) => (e.hidden ? null : e.textContent.trim()));
  // The page closes a popover when its button is scrolled off screen, and Escape's focus() on the previous button scrolls
  // (the event comes a frame later). So the button is scrolled into view first and the events are let through; a person
  // clicks a button they can see. (Without this the step "the help texts quote the live values" failed now and then.)
  const openHelp = async (key) => {
    await page.$eval(`.info[data-help="${key}"]`, (b) => b.scrollIntoView({ block: "center" }));
    await frames(3);
    await click(`.info[data-help="${key}"]`);
    await until(() => !document.getElementById("helpPopover").hidden);
    return popoverText();
  };

  // ---- device setup: what a person does to give a device its password ----
  // Opens the setup dialog of a device card, types a password and saves; the real call stores it, which is what makes
  // the `clients` feature of a router available (a reload picks that up). Waits for the dialog to close again.
  const signIn = async (card) => {
    await click(`${card} [data-action=openDeviceSetup]`);
    await until(() => document.getElementById("deviceSetupModal").classList.contains("active"));
    await page.$eval("#setupPassword", (i) => { i.value = ""; });
    // the device's password from the environment (test_ui_smoke.py): another one would be refused and counted as a
    // guess (pengumon.secret_binding); typed the same, it confirms that one for the device's address
    await page.type("#setupPassword", "smoke-pw");
    await page.evaluate(() => document.getElementById("btnSaveSetup").click());
    await waitText("#setupResult", /Success/);
    await until(() => !document.getElementById("deviceSetupModal").classList.contains("active"));
  };

  // ---- the access token's sign-in page (the `token` variant; PENGUMON_SMOKE_TOKEN is the token the app has) ----
  const signInWithToken = (p) => signInWith(process.env.PENGUMON_SMOKE_TOKEN ?? "", p);

  // ---- the page between step files: a known state (desktop, system theme, nothing stored, a fresh socket) ----
  async function resetPage() {
    if (!firefox) await page.emulateMediaFeatures([]); // CDP only
    await page.setViewport(DESKTOP);
    const clearState = () => page.evaluate(() => { localStorage.clear(); sessionStorage.clear(); window.__smokeMutate = null; });
    try {
      await clearState();
    } catch (e) {
      // The page has no origin that allows storage right now (localStorage "Access is denied": an error page, a blank
      // document, one being replaced). Go to the app first, then clear; the text is printed, not swallowed.
      console.log(`resetPage: storage was not available (${String(e.message ?? e).split("\n")[0]}); going back to the app first`);
      await page.goto(base + "/", { waitUntil: "load" });
      await clearState();
    }
    await page.evaluate(() => history.replaceState(null, "", location.pathname)); // no #tab or #dialog of the last file
    await page.reload({ waitUntil: "load" });
    await waitText("#wsText", /^Live/);
    await layoutMounted();
    await until(() => document.querySelectorAll("#hopMatrixBody tr [data-f=last]").length >= 5); // the first message has been drawn
  }

  // What each step gets: the kit's helpers (text, click, until, eq, ok, ...) and these.
  const ctx = {
    ...kit, firefox, client, base, outDir, variant, bare, report, fs, path, step: (name, fn) => runStep(name, fn, ctx),
    LINE, ROUTER, USUAL_PANELS, PHONE, DESKTOP, SHOTS, RANGE_AXIS, labelKind, systemTheme,
    chooseRange, rangeState, settled, forgetRequests, requestsTo, chartAxis, noSideways, axisOk, atEveryRange, everyLook, cardProblems, dialogProblems, openPanel,
    nextMessages, positionSettled, clickAt, chartLabels, hasChart, modalOpen, dialogKeys, tabStaysIn,
    layoutMounted, openLayout, pageReady, phone, noSideScroll, setTheme, pickMode, pickLook, flipMode, darkNow, stubFetch, youngData,
    dialogShot, shots, inspect, inspectNamed, canvasSig, inkedPixels, moduleUrl,
    popoverText, openHelp, showCard, signIn, signInWithToken, resetPage, motion, MOTION, WIDE_TYPE,
  };
  return ctx;
}
