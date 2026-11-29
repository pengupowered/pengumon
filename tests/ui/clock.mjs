// The browser runs' fake clock (scripts/test-ui.sh with PENGUMON_FAKE_EPOCH; docs/testing.md "Tests at other clock times").
// libfaketime shifts the clock of the test process and the app (they are preloaded with it), but not of Node and the
// browser: preloaded, it made Chromium about four times slower, and those runs then lost page loads and timing-sensitive
// steps at random (2026-11-22). Node and the page get the same shift here instead, in JavaScript: PENGUMON_FAKE_OFFSET_S
// (fake minus real, in seconds; test_ui_smoke.py sets it for Node) moves Date by that much. Importing this module shifts
// Node's own Date; lib.mjs adds shiftDate to every page before its first script.
//
// Only the wall clock moves: performance.now(), timers and animation frames stay real, as with libfaketime's
// FAKETIME_DONT_FAKE_MONOTONIC. What the browser does with its own clock is not shifted: cookie expiry (the app's cookie
// has a Max-Age, which counts from when the browser got it, so that is fine) and HTTP cache ages (only a revalidation more).

export const CLOCK_OFFSET_MS = Math.round(Number(process.env.PENGUMON_FAKE_OFFSET_S || 0) * 1000);

// Self-contained (no outside names): it is also sent to the page as source.
export function shiftDate(offsetMs) {
  if (!offsetMs || globalThis.Date.__shiftedBy !== undefined) return;
  const Real = globalThis.Date;
  const realNow = Real.now.bind(Real);
  const now = () => realNow() + offsetMs;
  // A Proxy keeps Date.prototype, instanceof, Date.UTC/parse and subclassing as they are; only "now" moves:
  // `new Date()`, `Date()` (the string) and `Date.now()`.
  globalThis.Date = new Proxy(Real, {
    construct: (target, args, newTarget) => Reflect.construct(target, args.length ? args : [now()], newTarget),
    apply: () => new Real(now()).toString(),
    get: (target, key, receiver) => (key === "now" ? now : key === "__shiftedBy" ? offsetMs : Reflect.get(target, key, receiver)),
  });
}

shiftDate(CLOCK_OFFSET_MS);
