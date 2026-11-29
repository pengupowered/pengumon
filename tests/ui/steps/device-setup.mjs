// The device setup dialog (one for every device).

export const subject = "dialog:device-setup";
export const variants = ["full"];

export const steps = [
  ["one setup dialog for every device: line and router sign-ins post through the delegated submit", async ({ LINE, ROUTER, click, eq, page, until, waitText }) => {
    for (const card of [LINE, ROUTER]) {
      await click(`${card} [data-action=openDeviceSetup]`);
      eq("setup open", await page.$eval("#deviceSetupModal", (m) => m.classList.contains("active")), true);
      await page.$eval("#setupPassword", (i) => { i.value = ""; });
      await page.type("#setupPassword", "smoke-pw"); // the environment's (test_ui_smoke.py): confirmed, not stored
      await page.evaluate(() => document.getElementById("btnSaveSetup").click());
      await waitText("#setupResult", /Success/);
      await until(() => !document.getElementById("deviceSetupModal").classList.contains("active"));
    }
  }],

  ["device setup dialog: credential sources, refused and unreachable results, the password is never echoed", async ({ ROUTER, click, eq, ok, page, shots, text, until, waitText }) => {
    await click(`${ROUTER} [data-action=openDeviceSetup]`);
    await until(() => document.getElementById("deviceSetupModal").classList.contains("active"));
    ok("the title names the device and the subtitle says what it is", /^Set up Example Router$/.test(await text("#setupTitle")) && /router/i.test(await text("#setupMeta")) && !/_/.test(await text("#setupMeta")));
    ok("sources note", /PENGUMON_DEVICE_[A-Z0-9_]+_PASSWORD/.test(await text("#setupSource")) && /secret file/.test(await text("#setupSource")));
    eq("password field", await page.$eval("#setupPassword", (i) => i.type), "password");
    await click("#btnShowPassword");
    eq("shown", await page.$eval("#setupPassword", (i) => i.type), "text");
    await click("#btnShowPassword");
    // The server's answers to the credentials call, played by the page: a refused sign-in, a silent device, and a saved one
    // that an environment variable outranks. The real call (success) was exercised by the step before.
    const answer = (body, status = 200) => page.evaluate((b, st) => {
      window.__realFetch = window.__realFetch || window.fetch;
      window.fetch = (url, opts) => (opts && opts.method === "POST" && String(url).endsWith("/credentials")
        ? Promise.resolve(new Response(JSON.stringify(b), { status: st })) : window.__realFetch(url, opts));
    }, body, status);
    const submit = async () => {
      await page.$eval("#setupPassword", (i) => { i.value = ""; });
      await page.type("#setupPassword", "hunter2-not-echoed");
      await page.evaluate(() => document.getElementById("btnSaveSetup").click());
    };
    await answer({ success: false, error_kind: "auth", snapshot: { status: "error", error_message: "Main router rejected the sign-in (HTTP 401)." } });
    await submit();
    await waitText("#setupResult", /Sign-in refused/);
    ok("the password is not echoed", !(await text("#deviceSetupModal")).includes("hunter2-not-echoed"));
    await shots("device-setup");
    await answer({ success: false, error_kind: "timeout", snapshot: { status: "error", error_message: "No answer from 192.0.2.10 after 10 s." } });
    await submit();
    await waitText("#setupResult", /Device unreachable/);
    await answer({ detail: "The device's address, kind or certificate check changed while this was open, so nothing was saved. Check the device in Settings > Devices and services, then set up its sign-in again." }, 409);
    await submit(); // moved while the dialog was open: nothing saved, and no refused sign-in
    await waitText("#setupResult", /changed while this was open/);
    ok("a moved device is not a refused password", !/refused/.test(await text("#setupResult")));
    await answer({ success: false, snapshot: { status: "unconfigured", error_message: "The address of router changed, so its saved password was removed." } });
    await submit(); // saved, not tried yet: says so, not "Sign-in refused"
    await waitText("#setupResult", /Saved\. It is tried at the next reading/);
    await answer({ detail: "Too many wrong tries for this password: it takes no confirmation for an hour, or until Pengumon restarts. Nothing was saved.", ask_current: false }, 429);
    await submit(); // the lock after wrong passwords lasts an hour, and the dialog says so (review 5, R6)
    await waitText("#setupResult", /Too many wrong tries.*an hour/s);
    ok("in open mode no current password is asked for", await page.$eval("#setupCurrentField", (f) => f.hidden));
    // with a password set, the owner gets past the lock with the current password: the dialog asks for it (review 6, N4)
    await answer({ detail: "Too many wrong tries for this password: it takes no confirmation for an hour, or until Pengumon restarts. Enter the current password to confirm it anyway. Nothing was saved.", ask_current: true }, 429);
    await submit();
    await waitText("#setupResult", /Too many wrong tries.*current password/s);
    ok("the current password's field shows, with the focus", await page.evaluate(() => !document.getElementById("setupCurrentField").hidden && document.activeElement === document.getElementById("setupCurrent")));
    eq("it is the dashboard's own password", await page.$eval("#setupCurrent", (i) => `${i.type}:${i.autocomplete}`), "password:current-password");
    await answer({ detail: "The current password is not right.", ask_current: true }, 429);
    await page.evaluate(() => { const was = window.fetch; window.fetch = (url, opts) => { if (opts && opts.method === "POST" && String(url).endsWith("/credentials")) window.__sentBody = JSON.parse(opts.body); return was(url, opts); }; });
    await page.type("#setupCurrent", "owner-current-pw");
    await submit();
    await waitText("#setupResult", /Not saved\. The current password is not right/);
    eq("the current password went with the try", await page.evaluate(() => window.__sentBody && window.__sentBody.current_password), "owner-current-pw");
    ok("and is not shown", !(await text("#deviceSetupModal")).includes("owner-current-pw"));
    await answer({ detail: "Too many requests; try again in 40s." }, 429); // the credentials route allows 5 a minute
    await submit();
    await waitText("#setupResult", /Too many tries/);
    ok("a rate limit is not a refused password", !/refused/.test(await text("#setupResult")));
    await answer({ detail: "The secrets file (secrets.json) is damaged, so it was not overwritten and nothing was saved." }, 500);
    await submit();
    await waitText("#setupResult", /secrets file .* is damaged/);
    ok("a server refusal is shown as it is, not as a refused sign-in", !/refused/.test(await text("#setupResult")));
    await answer({ success: true, overridden_by: "environment PENGUMON_DEVICE_ROUTER_PASSWORD", snapshot: null });
    await submit();
    await waitText("#setupResult", /Success.*ranks above/s);
    await until(() => !document.getElementById("deviceSetupModal").classList.contains("active"));
    await page.evaluate(() => { window.fetch = window.__realFetch; });
    await click(`${ROUTER} [data-action=openDeviceSetup]`);
    eq("hidden and empty on reopening", await page.$eval("#setupPassword", (i) => `${i.type}:${i.value}`), "password:");
    eq("the current password's field too", await page.$eval("#setupCurrentField", (f) => `${f.hidden}:${document.getElementById("setupCurrent").value}`), "true:");
    await click("[data-action=closeModal][data-arg=deviceSetupModal]");
  }],

  ["device setup: the router's fields are not offered the dashboard's own sign-in, and a typed password does not stay in the closed dialog", async ({ ROUTER, click, eq, page, until }) => {
    await click(`${ROUTER} [data-action=openDeviceSetup]`);
    await until(() => document.getElementById("deviceSetupModal").classList.contains("active"));
    // A saved dashboard sign-in (same address) is offered to a text field + current-password pair; "new-password" and "off" are not
    eq("user name: no autofill", await page.$eval("#setupUsername", (i) => i.autocomplete), "off");
    eq("password: a new password, never the saved one", await page.$eval("#setupPassword", (i) => i.autocomplete), "new-password");
    eq("privacy password: the same", await page.$eval("#setupPrivacy", (i) => i.autocomplete), "new-password");
    eq("the password managers that ignore autocomplete are told", await page.$$eval("#setupUsername, #setupPassword, #setupPrivacy", (els) => els.every((i) => i.hasAttribute("data-1p-ignore") && i.dataset.lpignore === "true")), true);
    await page.type("#setupPassword", "typed-not-sent");
    await click("[data-action=closeModal][data-arg=deviceSetupModal]");
    await until(() => !document.getElementById("deviceSetupModal").classList.contains("active"));
    eq("the password is gone from the closed dialog", await page.$eval("#setupPassword", (i) => `${i.type}:${i.value}`), "password:");
  }],

  ["an SNMPv3 device asks for its user, authentication and privacy passwords; an SNMPv2c one for its community string only", async ({ ROUTER, click, eq, ok, page, phone, noSideScroll, shots, stubFetch, text, until, waitText }) => {
    const devices = await page.evaluate(async () => (await (await fetch("/api/devices")).json()));
    const as = (signIn) => devices.map((d) => (d.id === "router" ? { ...d, driver: "snmp", sign_in: signIn } : d));
    const V3 = { username: "SNMPv3 user name", password: "Authentication password", privacy_password: "Privacy password" };
    // the credentials call answered by the page, keeping what was sent
    const capture = () => page.evaluate(() => {
      window.__realFetch = window.__realFetch || window.fetch;
      window.__sent = null;
      window.fetch = (url, opts) => {
        if (opts && opts.method === "POST" && String(url).endsWith("/credentials")) {
          window.__sent = JSON.parse(opts.body);
          return Promise.resolve(new Response(JSON.stringify({ success: true, snapshot: null }), { status: 200 }));
        }
        return window.__realFetch(url, opts);
      };
    });
    const open = async () => {
      await click(`${ROUTER} [data-action=openDeviceSetup]`);
      await until(() => document.getElementById("deviceSetupModal").classList.contains("active"));
    };
    const fill = (id, value) => page.$eval(id, (i, v) => { i.value = v; }, value);

    await stubFetch({ "GET /api/devices": { body: as(V3) } });
    await open();
    const shownField = (id) => page.$eval(id, (f) => !f.hidden && f.getClientRects().length > 0);
    eq("the user name field", await shownField("#setupUsernameField"), true);
    eq("the privacy password field", await shownField("#setupPrivacyField"), true);
    eq("the labels", [await text("#setupUsernameLabel"), await text("#setupPasswordLabel"), await text("#setupPrivacyLabel")].join("|"),
      "SNMPv3 user name|Authentication password|Privacy password");
    eq("the privacy password is hidden and required", await page.$eval("#setupPrivacy", (i) => `${i.type}:${i.required}:${i.value}`), "password:true:");
    ok("the sources name the privacy password's variable and file", /PENGUMON_DEVICE_ROUTER_PRIVACY_PASSWORD/.test(await text("#setupSource")) && /pengumon_router_privacy_password/.test(await text("#setupSource")));
    await click("#btnShowPrivacy");
    eq("shown on request", await page.$eval("#setupPrivacy", (i) => i.type), "text");
    eq("the other one stays hidden", await page.$eval("#setupPassword", (i) => i.type), "password");
    await click("#btnShowPrivacy");
    await shots("device-setup-snmpv3");
    await capture();
    await fill("#setupUsername", "monitor");
    await fill("#setupPassword", "auth-pass-not-echoed");
    await fill("#setupPrivacy", "priv-pass-not-echoed");
    await page.evaluate(() => document.getElementById("btnSaveSetup").click());
    await waitText("#setupResult", /Success/);
    const shownPlace = devices.find((d) => d.id === "router").place;
    ok("the place the dialog showed goes with it", typeof shownPlace === "string" && shownPlace.length > 0);
    eq("what was sent", JSON.stringify(await page.evaluate(() => window.__sent)),
      JSON.stringify({ username: "monitor", password: "auth-pass-not-echoed", place: shownPlace, privacy_password: "priv-pass-not-echoed" }));
    ok("no password is shown", !/not-echoed/.test(await text("#deviceSetupModal")));
    await until(() => !document.getElementById("deviceSetupModal").classList.contains("active"));
    await open();
    eq("both passwords are empty on reopening", await page.$eval("#setupPassword", (i) => i.value) + await page.$eval("#setupPrivacy", (i) => i.value), "");
    await click("[data-action=closeModal][data-arg=deviceSetupModal]");
    await phone(async () => {
      await open();
      ok("phone width: no sideways scroll", await noSideScroll("deviceSetupModal"));
      await click("[data-action=closeModal][data-arg=deviceSetupModal]");
    });

    await stubFetch({ "GET /api/devices": { body: as({ username: null, password: "Community string", privacy_password: null }) } });
    await open();
    eq("SNMPv2c: no user name field", await shownField("#setupUsernameField"), false);
    eq("SNMPv2c: no privacy password field", await shownField("#setupPrivacyField"), false);
    eq("SNMPv2c: the password is the community string", await text("#setupPasswordLabel"), "Community string");
    ok("SNMPv2c: the sources name no privacy password", !/PRIVACY/.test(await text("#setupSource")));
    await capture();
    await fill("#setupPassword", "community-not-echoed");
    await page.evaluate(() => document.getElementById("btnSaveSetup").click());
    await waitText("#setupResult", /Success/);
    ok("SNMPv2c: no privacy password is sent", !("privacy_password" in await page.evaluate(() => window.__sent)));
    await until(() => !document.getElementById("deviceSetupModal").classList.contains("active"));
    await page.evaluate(() => { window.fetch = window.__realFetch; });
    await stubFetch(null);
    await open();
    eq("a device without sign_in keeps the usual labels", [await text("#setupUsernameLabel"), await text("#setupPasswordLabel")].join("|"), "Username|Password");
    eq("and no privacy password", await shownField("#setupPrivacyField"), false);
    await click("[data-action=closeModal][data-arg=deviceSetupModal]");
  }],

  ["a device that needs no sign-in (UPnP) has no Setup button on its card; the others keep theirs", async ({ LINE, ROUTER, eq, page, stubFetch, until }) => {
    const devices = await page.evaluate(async () => (await (await fetch("/api/devices")).json()));
    await stubFetch({ "GET /api/devices": { body: devices.map((d) => (d.id === "router" ? { ...d, needs_sign_in: false } : d)) } });
    await until((r) => document.querySelector(`${r} [data-action=openDeviceSetup]`), ROUTER);
    const shown = (card) => page.$eval(`${card} [data-action=openDeviceSetup]`, (b) => b.getClientRects().length > 0);
    eq("the router's Setup button", await shown(ROUTER), false);
    eq("the modem's Setup button", await shown(LINE), true);
    await stubFetch(null);
  }],
];
