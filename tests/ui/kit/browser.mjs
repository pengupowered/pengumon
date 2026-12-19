// The browser and its page for a browser run, with what every app needs from them: errors are collected (page errors, console
// errors, CSP violations, failed and refused requests, dialogs), and the helpers that know nothing of the app's own pages.
// The app's lib.mjs calls openBrowser() and adds the helpers that do.
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

// host: the name the browser opens the app by, mapped to 127.0.0.1. Not a local name on purpose: a page on 127.0.0.1 or
//   localhost is a secure context, where the Clipboard API, notifications and downloads work, which hides what fails for a
//   person who opens http://homeserver:8000 from another machine.
// firefox: Firefox over WebDriver BiDi, with firefoxPrefs; otherwise Chromium over CDP, with args (words in a string).
// everyPage(page): run on this page and on each page of the contexts a step opens, before its first document.
// knownErrors: console errors the app makes on purpose. firefoxNoise: messages and addresses Firefox reports as errors that the
//   page did not make. knownResponse(status, url): an answer of 400 or more that is right.
//   patience: how long until() waits, in ms.
export async function openBrowser({ base, outDir, host, viewport, firefox = false, args = "", firefoxPrefs = {}, everyPage = async () => {},
  knownErrors = [], firefoxNoise = [], knownResponse = () => false, patience = 15000 }) {
  const puppeteer = createRequire(path.join(process.env.PGBROWSER, "package.json"))("puppeteer-core");
  fs.mkdirSync(outDir, { recursive: true });
  const named = firefox ? "FIREFOX_EXECUTABLE_PATH" : "PUPPETEER_EXECUTABLE_PATH";
  const executablePath = process.env[named];
  if (!executablePath) {
    console.error(`${named} is not set: point it at the browser's executable (scripts/test-ui.sh does this in the container).`);
    process.exit(2);
  }
  const browser = firefox
    // network.dns.localDomains: these names resolve to the loopback address (the container has no network and no DNS)
    ? await puppeteer.launch({ browser: "firefox", protocol: "webDriverBiDi", executablePath, headless: true, extraPrefsFirefox: { "network.dns.localDomains": host, ...firefoxPrefs } })
    : await puppeteer.launch({ executablePath, args: [...args.split(/\s+/).filter(Boolean), `--host-resolver-rules=MAP ${host} 127.0.0.1`], headless: true });
  const prepared = async (p) => { await everyPage(p); return p; };
  const createBrowserContext = browser.createBrowserContext.bind(browser);
  browser.createBrowserContext = async (...a) => {
    const context = await createBrowserContext(...a);
    const newPage = context.newPage.bind(context);
    context.newPage = async () => prepared(await newPage());
    return context;
  };
  const page = await prepared(await browser.newPage());
  await page.setViewport(viewport);
  await page.evaluateOnNewDocument(() => {
    // The page is not a secure context (host), so it has no navigator.clipboard, as for a person on the LAN: it copies through
    // a hidden textarea and execCommand("copy"). window.__clip() is what that last copied, taken from the copy event (the
    // system clipboard of a headless browser cannot be read).
    let clip = "";
    document.addEventListener("copy", () => {
      const box = [...document.querySelectorAll("textarea")].find((t) => t.selectionStart !== t.selectionEnd);
      clip = box ? box.value.slice(box.selectionStart, box.selectionEnd) : String(getSelection());
    }, true);
    window.__clip = () => clip;
    window.__csp = [];
    document.addEventListener("securitypolicyviolation", (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`));
    // window.__waiting: the page's fetch calls without an answer yet (answered() below)
    const real = window.fetch;
    window.__waiting = 0;
    window.fetch = (...a) => {
      const done = () => { window.__waiting--; };
      window.__waiting++;
      const answer = real.apply(window, a);
      answer.then(done, done);
      return answer;
    };
  });

  // ---- what goes wrong ----
  const problems = [];
  const dialogs = [];
  // A step that ends the page's sign-in on purpose (expectRefusals(true)) expects 401s until it says otherwise.
  let refusalsExpected = false;
  const expectRefusals = (on) => { refusalsExpected = on; };
  // A step that makes the server answer a status on purpose says which until it says none.
  let statusExpected = [];
  const expectStatus = (...codes) => { statusExpected = codes; };
  const expected = (status, url) => (refusalsExpected && status === 401) || statusExpected.includes(status) || knownResponse(status, url);
  // Firefox also reports a module import that a reload canceled (a module that is really missing is an HTTP 404 as well, which
  // is still a problem), and a fetch a reload canceled: the page's .catch logs the error, which Firefox's console gives as
  // "undefined" (a request that really failed is a requestfailed or an HTTP status, still a problem).
  const FIREFOX_NOISE = [/error loading dynamically imported module/, /^undefined$/, ...firefoxNoise];
  const noise = (words) => firefox && FIREFOX_NOISE.some((re) => re.test(words));
  page.on("pageerror", (e) => { if (!noise(e.message)) problems.push(`pageerror: ${e.message}`); });
  page.on("console", async (m) => {
    if (m.type() !== "error") return;
    let words = m.text();
    // Firefox gives an Error argument as "JSHandle@error": read its message
    if (/^JSHandle@/.test(words)) words = (await Promise.all(m.args().map((a) => a.evaluate((v) => (v instanceof Error ? v.message : String(v))).catch(() => "")))).join(" ");
    const status = Number(/status of (\d{3})/.exec(words)?.[1]);
    if (status && expected(status, m.location()?.url ?? "")) return;
    if (!knownErrors.some((re) => re.test(words)) && !noise(words)) problems.push(`console.error: ${words}`);
  });
  // Firefox also reports a request that a reload or navigation canceled (NS_BINDING_ABORTED); Chromium does not here.
  page.on("requestfailed", (r) => {
    const why = r.failure()?.errorText;
    if (firefox && (why === "NS_BINDING_ABORTED" || firefoxNoise.some((re) => re.test(r.url())))) return;
    problems.push(`requestfailed: ${r.url()} ${why}`);
  });
  page.on("response", (r) => {
    if (r.url().startsWith(base) && r.status() >= 400 && !noise(r.url()) && !expected(r.status(), r.url())) problems.push(`HTTP ${r.status()}: ${r.url()}`);
  });
  page.on("dialog", (d) => { dialogs.push(`${d.type()}: ${d.message()}`); d.dismiss(); });

  // ---- waiting ----
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // Waits until fn(...a), run in the page, is true. One that throws (the element it reads is not there yet) counts as not yet:
  // puppeteer's own poll would stop at the first error without a word and wait for nothing until the time is up.
  const until = (fn, ...a) => {
    const careful = new Function("...a", `try { const is = (${fn})(...a); window.__untilError = ""; return is; } catch (e) { window.__untilError = String(e); return false; }`);
    return page.waitForFunction(careful, { timeout: patience }, ...a).catch(async (e) => {
      const threw = await page.evaluate(() => window.__untilError).catch(() => "");
      throw new Error(`${e.message}${threw ? ` (${threw})` : ""} while waiting for ${String(fn).slice(0, 160)} with ${JSON.stringify(a)}`);
    });
  };
  // n animation frames: a scroll or resize event the page was sent has been delivered (they fire at the start of a frame)
  const frames = (n = 3) => page.evaluate((k) => new Promise((r) => { const tick = (i) => (i ? requestAnimationFrame(() => tick(i - 1)) : r()); tick(k); }), n);
  // The API requests still waiting for an answer. A reload cuts the old page's off and not every one is reported: they are
  // forgotten when the new document is asked for, and again when its answer starts.
  const inflight = new Set();
  page.on("request", (r) => {
    if (r.isNavigationRequest()) inflight.clear();
    if (/\/api\//.test(r.url())) inflight.add(r);
  });
  page.on("response", (r) => { if (r.request().isNavigationRequest()) inflight.clear(); });
  for (const end of ["requestfinished", "requestfailed"]) page.on(end, (r) => inflight.delete(r));
  // Waits until no API request has been waiting for a moment (so one that follows another counts), at most 10 s. A page with a
  // live socket never lets the network go idle: this is what to wait for instead. An app builds its settled() on it.
  // Both are asked: the browser's events know when a body has arrived, but on a busy machine Firefox tells of a request some
  // time after it was made; the page's own count knows of it at once.
  const answered = async () => {
    const began = Date.now();
    for (let quiet = 0; quiet < 3 && Date.now() - began < 10000;) {
      const asked = await page.evaluate(() => window.__waiting).catch(() => 1); // (no answer: the page is being replaced)
      quiet = inflight.size || asked ? 0 : quiet + 1;
      await sleep(15);
    }
  };
  // Waits until the layout has stopped moving after a resize, a tab switch or a reload: the page's size and its canvases' have
  // been the same for 8 frames in a row (at most 4 s, then the step carries on and its own checks decide).
  const layoutSettled = () => page.evaluate(() => new Promise((r) => {
    const sig = () => `${innerWidth}x${innerHeight} ${document.documentElement.scrollWidth}x${document.documentElement.scrollHeight} ${[...document.querySelectorAll("canvas")].map((c) => c.width).join(",")}`;
    const t0 = performance.now();
    let last = sig();
    let same = 0;
    const tick = () => {
      const now = sig();
      same = now === last ? same + 1 : 0;
      last = now;
      if (same >= 8 || performance.now() - t0 > 4000) r();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }));

  // ---- reading, clicking, checking ----
  const stats = { steps: [], failed: [], assertions: 0, seconds: {} };
  const eq = (what, got, want) => { stats.assertions++; if (got !== want) throw new Error(`${what}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`); };
  const ok = (what, cond) => { stats.assertions++; if (!cond) throw new Error(what); };
  const text = (sel) => page.$eval(sel, (e) => e.textContent);
  const count = (sel) => page.$$eval(sel, (els) => els.length);
  const shown = (sel) => page.$eval(sel, (e) => getComputedStyle(e).display !== "none");
  const visible = (sel) => page.$eval(sel, (e) => { const r = e.getBoundingClientRect(); return getComputedStyle(e).display !== "none" && r.width > 0 && r.height > 0; });
  // el.click() instead of a mouse click: panels are drawn again when data arrives, which can detach the target mid-click.
  const click = (sel) => page.evaluate((s) => document.querySelector(s).click(), sel);
  const waitText = (sel, re) => until((s, r) => new RegExp(r).test(document.querySelector(s)?.textContent ?? ""), sel, re.source);
  const waitCount = (sel, n) => until((s, k) => document.querySelectorAll(s).length === k, sel, n);
  const panelOrder = () => page.$$eval("[data-panel]", (els) => els.map((e) => e.dataset.panel));
  const shot = (name, opts = {}) => page.screenshot({ path: path.join(outDir, `ps-${name}.png`), ...opts });
  const snap = (file, opts = {}) => page.screenshot({ path: path.join(outDir, file), ...opts });

  // Signs `p` (this page, or a page of another browser context) in the way a person does: open the dashboard, get the sign-in
  // page, type the token, land on the dashboard.
  const signInWith = async (token, p = page) => {
    await p.goto(base + "/", { waitUntil: "load" });
    if (new URL(p.url()).pathname !== "/login") throw new Error(`expected the sign-in page, got ${p.url()}`);
    await p.type("input[name=token]", token);
    await Promise.all([p.waitForNavigation({ waitUntil: "load" }), p.click("button[type=submit]")]);
    if (new URL(p.url()).pathname !== "/") throw new Error(`the sign-in did not reach the dashboard: ${p.url()}`);
    if (await p.evaluate(() => window.isSecureContext)) throw new Error("the page is a secure context: the run must open the app by its host name");
  };

  // A step: runs fn(ctx); a failure is recorded with a screenshot. The progress on stderr says where a run was when its time
  // limit cut it off, and what each step took.
  const runStep = async (name, fn, ctx) => {
    const t0 = Date.now();
    const took = () => (stats.seconds[name] = Math.round((Date.now() - t0) / 100) / 10).toFixed(1);
    process.stderr.write(`step: ${name.slice(0, 110)}\n`);
    try {
      await fn(ctx);
      stats.steps.push(name);
      process.stderr.write(`  done in ${took()} s\n`);
      return true;
    } catch (e) {
      const message = String(e.message ?? e);
      process.stderr.write(`  failed after ${took()} s: ${message.slice(0, 200)}\n`);
      process.stderr.write(String(e.stack ?? "").split("\n").filter((l) => /steps\//.test(l)).slice(0, 3).map((l) => `${l}\n`).join("")); // where in the step file
      stats.failed.push({ step: name, error: message });
      await page.screenshot({ path: path.join(outDir, stats.failed.length === 1 ? "failure.png" : `failure-${stats.failed.length}.png`) }).catch(() => {});
      return false;
    }
  };

  return { browser, page, problems, dialogs, stats, expectRefusals, expectStatus, sleep, until, frames, answered, layoutSettled, eq, ok, text, count, shown, visible,
    click, waitText, waitCount, panelOrder, shot, snap, signInWith, runStep };
}
