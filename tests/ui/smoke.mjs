// Browser smoke test of the dashboard: the runner. Usage: node smoke.mjs BASE_URL OUT_DIR VARIANT [SHARD]
// SHARD "i/n" (1 based) runs only the i-th of n slices of the step files, so the long `full` variant can run as several
// apps and browsers side by side (test_ui_smoke.py); the slices are balanced by the weights in SHARD_WEIGHT below.
// (PGBROWSER = dir with node_modules/puppeteer-core; variants: full, bare, tworouters, unknownline, longpath, token, viewonly, firstrun, see test_ui_smoke.py)
// Supported way to run it: scripts/test-ui.sh (locked-down container, see Dockerfile.ui); the image sets PGBROWSER,
// PUPPETEER_EXECUTABLE_PATH (Debian's chromium) and PENGUMON_BROWSER_ARGS. Alternative: an installed Chrome (e.g. on
// Windows) named by PUPPETEER_EXECUTABLE_PATH, with puppeteer-core installed from tests/ui/runner/package-lock.json into $PGBROWSER.
// PUPPETEER_EXECUTABLE_PATH is required. It is launched with puppeteer's default arguments plus the space separated
// PENGUMON_BROWSER_ARGS (in the container: --no-sandbox).
//
// This file says what only Pengumon knows; kit/runner.mjs finds the step files (steps/*.mjs, see docs/testing.md), checks them and
// runs the steps of this variant. The steps drive the page the way a person does (header buttons, the incident table, the
// inspector, forms). A file that exports `runsLast = true` goes after all others (add-target.mjs: it adds a real target).
import fs from "node:fs";
import path from "node:path";
import { createContext } from "./lib.mjs"; // (first: with a fake clock it shifts Node's own Date)
import { run } from "./kit/runner.mjs";

// Seconds each step file takes in the `full` variant (measured; the run prints them as fileMs), only to balance the slices.
const SHARD_WEIGHT = { "core.mjs": 73.5, "settings.mjs": 58.5, "incidents.mjs": 27.5, "path-editor.mjs": 24.5, "diagnosis.mjs": 21.5, "latency.mjs": 19,
  "router.mjs": 14, "speed.mjs": 14, "device-setup.mjs": 12.5, "strips.mjs": 9.5, "dossier.mjs": 9.5, "ai-pack.mjs": 9, "traffic.mjs": 8,
  "matrix.mjs": 7.5, "alerts.mjs": 5.5, "layout.mjs": 5.5, "line.mjs": 3, "add-target.mjs": 3, "report.mjs": 3, "target-history.mjs": 2.5,
  "heat.mjs": 2, "services.mjs": 1.5, "trace.mjs": 1, "sign-out.mjs": 0.5 };
// The `longhistory` variant runs few steps of long files; seconds each file takes there (measured), for the same balancing.
const LONG_WEIGHT = { "router.mjs": 29, "core.mjs": 27.5, "target-history.mjs": 12, "incidents.mjs": 10.5, "line.mjs": 10, "traffic.mjs": 10,
  "latency.mjs": 5.5, "heat.mjs": 5.5, "report.mjs": 4.5, "strips.mjs": 4, "speed.mjs": 3.5 };

await run({
  here: import.meta.dirname, createContext, defaultVariant: "full", weights: (variant) => (variant === "longhistory" ? LONG_WEIGHT : SHARD_WEIGHT),
  dialogs: fs.readdirSync(path.join(import.meta.dirname, "../../src/pengumon/web/static/dialogs")),
  // PENGUMON_BROWSER=firefox: one pass in Firefox (WebDriver BiDi), only these step files (docs/testing.md). A step that needs
  // a Chromium-only API, or tests nothing a browser does its own way, says so with the option `chromiumOnly: "<reason>"`;
  // Firefox skips it and prints the reason.
  firefoxFiles: ["core.mjs", "settings.mjs"],
  only: process.env.PENGUMON_STEP_ONLY, // (debugging: only the steps whose "<subject>: <name>" holds this text)
  ready: async ({ layoutMounted, page, signInWithToken, variant }, first) => {
    // The page's clock is the app's (clock.mjs; with a fake clock only the app is preloaded with libfaketime): otherwise every
    // stored time is hours or days away from the page's "now". The response's Date header is the app's clock, to the second.
    const served = Date.parse(first?.headers().date ?? "");
    const skew = (await page.evaluate(() => Date.now())) - served;
    if (variant === "token") await signInWithToken(); // the app has an access token: its sign-in page comes first
    await layoutMounted();
    return Math.abs(skew) < 5000 ? [] : [`the page's clock is ${Math.round(skew / 1000)} s off the app's (its Date header: ${first?.headers().date})`];
  },
});
