// Card tests: the page is loaded once, without its start script (so no live data), and every card is drawn from the sample
// data its model exports, in every theme at every width below. docs/testing.md, "Card tests".
// Usage: node run.mjs BASE [PANEL]   (tests/test_ui_cards.py starts the app). CARD_SHOTS=<dir>: a picture of each card with a problem.
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const PANELS = path.resolve(here, "../../../src/pengumon/web/static/panels");
const WIDTHS = [1400, 1280, 900, 390];
const [base, only] = process.argv.slice(2);
const began = Date.now();

// Every card whose folder has a module exporting fixture(): a new card is tested without being named here.
const files = {};
for (const panel of fs.readdirSync(PANELS)) {
  const file = fs.readdirSync(path.join(PANELS, panel)).find((f) => f.endsWith(".js") && /^export (async )?function fixture\b/m.test(fs.readFileSync(path.join(PANELS, panel, f), "utf8")));
  if (!file) { console.error(`panels/${panel}: no module exports fixture(), the card's sample data (docs/themes.md, "Drawing a card")`); process.exit(1); }
  if (!only || only === panel) files[panel] = `panels/${panel}/${file}`;
}

const puppeteer = createRequire(path.join(process.env.PGBROWSER, "package.json"))("puppeteer-core");
const browser = await puppeteer.launch({ executablePath: process.env.PUPPETEER_EXECUTABLE_PATH, headless: true,
  args: (process.env.PENGUMON_BROWSER_ARGS ?? "").split(/\s+/).filter(Boolean) });
const problems = [];
let drawn = 0;
try {
  const page = await browser.newPage();
  page.on("pageerror", (e) => problems.push(`page error: ${e.message ?? e}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    const { pathname } = new URL(request.url());
    const script = (body) => request.respond({ status: 200, contentType: "text/javascript", body });
    if (pathname.endsWith("/js/main.js")) return script("");
    if (pathname.startsWith("/card-tests/")) return script(fs.readFileSync(path.join(here, "..", pathname.replace("/card-tests/", "")), "utf8"));
    return request.continue();
  });
  await page.emulateMediaFeatures([{ name: "prefers-reduced-motion", value: "reduce" }]);
  await page.goto(`${base}/`, { waitUntil: "load" });
  const states = await page.evaluate(async (f) => (await import("/card-tests/cards/page.mjs")).prepare(f), files);
  const looks = await page.evaluate(async () => (await import("/card-tests/cards/page.mjs")).looks());
  const most = Math.max(...Object.values(states).map((s) => s.length));
  for (const look of looks) {
    await page.evaluate(async (l) => (await import("/card-tests/cards/page.mjs")).wear(l), look);
    for (const width of WIDTHS) {
      await page.setViewport({ width, height: 900 });
      problems.push(...(await page.evaluate(async () => (await import("/card-tests/cards/page.mjs")).updateBar())).map((p) => `${look}, ${width} px: ${p}`));
      for (let n = 0; n < most; n++) {
        const result = await page.evaluate(async (l, i) => (await import("/card-tests/cards/page.mjs")).drawAll(l, i), look, n);
        drawn += result.drawn.length;
        for (const p of result.problems) {
          problems.push(`${look}, ${width} px: ${p}`);
          if (process.env.CARD_SHOTS) {
            const card = await page.$(`[data-panel="${p.split(" ")[0]}"] .panel`);
            await card.screenshot({ path: path.join(process.env.CARD_SHOTS, `${look}-${width}-${p.split(" ")[0]}-${n}.png`) });
          }
        }
      }
    }
  }
  const expected = Object.values(states).flat().length * looks.length * WIDTHS.length;
  if (drawn !== expected || looks.length < 2) problems.push(`drew ${drawn} cards, expected ${expected} (${looks.length} themes)`);
  console.log(`${drawn} cards drawn (${Object.keys(states).length} cards, ${looks.length} themes, ${WIDTHS.length} widths) in ${((Date.now() - began) / 1000).toFixed(1)} s`);
} finally {
  await browser.close();
}
for (const p of problems) console.error(p);
process.exit(problems.length ? 1 : 0);
