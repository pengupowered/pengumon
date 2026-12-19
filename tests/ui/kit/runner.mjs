// Runs an app's step files in one browser: finds them (steps/*.mjs), checks them (guards.mjs), runs the steps of one variant and
// reports every failure, not only the first. The run fails on a failed step, a page error, a console error, a CSP violation,
// an unexpected dialog or a failed request. The app's smoke.mjs calls run() with what only it knows.
//
// A step file exports `subject` ("core", "panel:<id>" or "dialog:<id>"), `steps` ([[name, fn, options], ...]) and, when not the
// default, `variants`. Options of a step: { variants, fatal: true (a failure ends the run), chromiumOnly: "<reason>" }.
// Order: core.mjs, the panels in the order they have on the page, the dialogs by name, then the files that export
// `runsLast = true`. Before each file after the first the page is reset, so a file relies only on its own earlier steps; a
// step that fails ends its file (the page is in an unknown state), not the run.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { checkSources, checkSubjects, ownedNames } from "./guards.mjs";

// Which of `count` slices each unit runs in, so a long variant can run as several browsers side by side: the heaviest unit
// first, into the lightest slice. units: Map(name -> seconds). Returns Map(name -> 1..count).
export function slices(units, count) {
  const load = Array(count).fill(0);
  const slice = new Map();
  for (const [name, seconds] of [...units].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))) {
    const k = load.indexOf(Math.min(...load));
    load[k] += seconds;
    slice.set(name, k + 1);
  }
  return slice;
}

// here: the folder with lib.mjs and steps/. dialogs: the ids of the app's dialogs. defaultVariant: for steps that name none.
// createContext({ base, outDir, variant }): the app's lib.mjs; what each step gets. Needs resetPage() and step(name, fn).
// weights(variant): { "<file>": seconds }, only to balance the slices (a run prints what each file took as fileMs).
// firefoxFiles: the step files that run in Firefox. only: run just the steps whose "<subject>: <name>" holds this text.
// ready(ctx, response): waits for the page's first load (`response`) to be up, signs in if it must; a list it returns is problems.
export async function run({ here, dialogs, createContext, defaultVariant, weights = () => ({}), firefoxFiles = [], only = "", ready }) {
  const [base, outDir, variant, shard = "1/1"] = process.argv.slice(2);
  const [shardIndex, shardCount] = shard.split("/").map(Number);
  const stepsDir = path.join(here, "steps");
  const modules = [];
  const sources = [];
  for (const file of fs.readdirSync(stepsDir).filter((f) => f.endsWith(".mjs")).sort()) {
    sources.push({ file, source: fs.readFileSync(path.join(stepsDir, file), "utf8") });
    modules.push({ file, ...(await import(pathToFileURL(path.join(stepsDir, file)).href)) });
  }
  const early = checkSources(sources, ownedNames(path.join(here, "lib.mjs")));
  for (const m of modules) if (!Array.isArray(m.steps) || typeof m.subject !== "string") early.push(`${m.file}: must export subject and steps`);

  const ctx = await createContext({ base, outDir, variant });
  const { browser, firefox, page, problems, stats } = ctx;
  const response = await page.goto(base + "/", { waitUntil: "load" });
  const unready = await ready(ctx, response);
  if (Array.isArray(unready)) early.push(...unready); // (a wait helper returns a handle of the browser's)
  const panels = await ctx.panelOrder(); // from the page itself: the panels the server found
  early.push(...checkSubjects(modules.filter((m) => typeof m.subject === "string"), panels, dialogs));
  if (early.length) {
    console.log(JSON.stringify({ failed: "step files", passed: [], problems: early }, null, 1));
    await browser.close();
    process.exit(1);
  }

  const rank = (m) => (m.runsLast ? 3 : m.subject === "core" ? 0 : m.subject.startsWith("panel:") ? 1 : 2);
  const panelRank = (m) => (m.subject.startsWith("panel:") ? panels.indexOf(m.subject.slice(6)) : 0);
  modules.sort((a, b) => rank(a) - rank(b) || panelRank(a) - panelRank(b) || a.file.localeCompare(b.file));
  const todoOf = (m) => m.steps.filter(([name, , o]) => (o?.variants ?? m.variants ?? [defaultVariant]).includes(variant) && !(firefox && o?.chromiumOnly) && `${m.subject}: ${name}`.includes(only));
  let mine = modules.filter((m) => (!firefox || firefoxFiles.includes(m.file)) && todoOf(m).length);
  const unitOf = (m) => (m.runsLast ? "runsLast" : m.file); // (the files that run last build on one another: one unit)
  if (shardCount > 1) {
    const units = new Map();
    for (const m of mine) units.set(unitOf(m), (units.get(unitOf(m)) ?? 0) + (weights(variant)[m.file] ?? todoOf(m).length));
    const slice = slices(units, shardCount);
    mine = mine.filter((m) => slice.get(unitOf(m)) === shardIndex); // (each slice keeps the order above)
  }

  const skipped = firefox ? mine.flatMap((m) => m.steps.filter(([, , o]) => o?.chromiumOnly).map(([name, , o]) => `${m.subject}: ${name} (not in Firefox: ${o.chromiumOnly})`)) : [];
  const fileMs = {};
  for (const [n, m] of mine.entries()) {
    const todo = todoOf(m);
    const t0 = Date.now();
    if (n) await ctx.resetPage();
    let failed = null;
    for (const [i, [name, fn, options]] of todo.entries()) {
      if (await ctx.step(`${m.subject}: ${name}`, fn)) continue;
      failed = { i, fatal: options?.fatal };
      break; // the rest of this file would start from a page in an unknown state
    }
    fileMs[m.file] = Date.now() - t0;
    if (failed?.fatal) break;
    if (failed) skipped.push(...todo.slice(failed.i + 1).map(([name]) => `${m.subject}: ${name}`));
  }

  await new Promise((r) => setTimeout(r, 1500)); // late errors (a live message, timers, requests still waiting)
  const csp = await page.evaluate(() => window.__csp);
  const scripts = await page.$$eval("script[src]", (s) => s.map((e) => `${e.type || "classic"} ${e.getAttribute("src")}`));
  if (csp.length) problems.push(`CSP violations: ${csp.join("; ")}`);
  if (ctx.dialogs.length) problems.push(`unexpected dialogs: ${ctx.dialogs.join("; ")}`);
  const slowest = Object.entries(stats.seconds).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([name, s]) => `${s.toFixed(1)} s ${name}`); // (where the time goes)
  console.log(JSON.stringify({ steps: stats.steps.length, assertions: stats.assertions, failed: stats.failed, skipped, passed: stats.steps, scripts, ...ctx.report, fileMs, slowest, problems }, null, 1));
  await browser.close();
  process.exit(stats.failed.length || problems.length ? 1 : 0);
}
