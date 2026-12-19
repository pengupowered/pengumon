// What the page makes of the server's answers: errors in words, the sign-in rule, a save that someone else overtook, the
// settings' revision, a discovery that never ends, and the notice that the server was updated.
import { answered, dashboard, livePage, press, serve } from "./page-stub.mjs";
import assert from "node:assert/strict";
import { mock, test } from "node:test";

const { updateBar } = livePage("updateBar");
const { bus } = await dashboard("js/bus.js");
const { ApiError, detailText, getJson, request } = await dashboard("js/api.js");
const { refusedSignIn } = await dashboard("js/session.js");
const { initSettingsValues, saveSettingValues, settingsValues } = await dashboard("js/settings-values.js");

test("the server's error as a sentence: a string, a list of messages, else the fallback", () => {
  const say = (detail) => detailText(detail, "fallback");
  assert.deepEqual([say("Too bad"), say([{ msg: "Value error, bad one" }, { msg: "worse" }]), say([]), say(undefined), say("")],
    ["Too bad", "bad one · worse", "fallback", "fallback", "fallback"]);
});

test("only a 401 that asks for a sign-in sends the page to sign in", () => {
  const refused = (status, headers) => refusedSignIn(new Response("{}", { status, headers }));
  const bearer = { "WWW-Authenticate": 'Bearer realm="x"' };
  assert.deepEqual([refused(401, bearer), refused(401), refused(403, bearer), refused(200)], [true, false, false, false]);
});

test("a refused answer still answers, also when it is a proxy's page", async () => {
  serve((path) => (path === "/422" ? { status: 422, body: { detail: [{ loc: ["body", "x"], msg: "Value error, nope" }] } } : { status: 502, body: "<html>proxy</html>" }));
  const refused = await request("/422", { json: { a: 1 } });
  assert.deepEqual([refused.ok, refused.status, detailText(refused.detail, "")], [false, 422, "nope"]);
  const proxy = await request("/502");
  assert.deepEqual([proxy.ok, proxy.status, proxy.data, proxy.detail], [false, 502, {}, undefined]);
  await assert.rejects(getJson("/502"), (e) => e instanceof ApiError && e.message === "HTTP 502" && e.status === 502);
});

test("a setting saved by someone else meanwhile: the revision is read again and the save tried once more", async () => {
  const save = async (conflicts) => {
    const calls = [];
    let revision = 6;
    serve((path, { method = "GET", body }) => {
      calls.push(`${method} ${path}${body ? ` at ${JSON.parse(body).base_revision}` : ""}`);
      if (method === "GET") return { body: { revision: revision++, values: {} } };
      return conflicts-- > 0 ? { status: 409, body: { conflicts: [] } } : {};
    });
    return [(await saveSettingValues({ "line.down_mbps": 500 })).status, calls];
  };
  const [read, put] = ["GET /api/settings/values", "PUT /api/settings at"];
  assert.deepEqual(await save(1), [200, [read, `${put} 6`, read, `${put} 7`]]);
  assert.deepEqual(await save(2), [409, [read, `${put} 6`, read, `${put} 7`]], "once more, not for ever");
});

test("the settings in the page are read again only when a message has another revision", async () => {
  const render = (revision) => { Object.assign(document.body.dataset, { settings: '{"line.down_mbps":500}', settingsRevision: revision }); return initSettingsValues(); };
  let reads = 0;
  serve(() => { reads += 1; return { body: { revision: 9, values: { "line.down_mbps": 900 } } }; });
  const hear = async (revision) => { bus.publish("settings_revision", revision); await answered(); await new Promise((r) => setImmediate(r)); return [reads, settingsValues()["line.down_mbps"]]; };
  await render("9");
  assert.deepEqual(await hear(9), [0, 500]);
  await render("8");
  assert.deepEqual(await hear(9), [1, 900], "a Save between the render and the first message");
  assert.deepEqual(await hear(9), [1, 900]);
});

test("a discovery that never ends is given up", { timeout: 5000 }, async () => {
  const { waitDiscovery } = await dashboard("js/path-api.js");
  serve(() => ({ body: { state: "running", progress: "x" } }));
  await assert.rejects(waitDiscovery("stuck", () => {}, 5, 60), /too long/);
});

test("the update bar offers a newer server version, once per version", async () => {
  let version = "1.0.0";
  serve(() => ({ body: { status: "ok", version } }));
  updateBar.hidden = true;
  mock.timers.enable({ apis: ["setInterval"] });
  (await dashboard("js/update-bar.js")).initUpdateBar();
  const offered = async () => {
    for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r));
    return updateBar.hidden ? null : updateBar.querySelector('[data-f="version"]').textContent;
  };
  const restart = (now) => { version = now; bus.publish("connection", "open"); return offered(); }; // the socket comes back
  assert.equal(await offered(), null);
  assert.equal(await restart("1.0.0"), null, "a restart without an update");
  assert.equal(await restart("9.9.9"), "9.9.9");
  press("closeUpdateBar");
  assert.equal(await restart("9.9.9"), null, "closed for this version");
  assert.equal(await restart("9.9.10"), "9.9.10", "a newer one shows it again");
  press("closeUpdateBar");
  version = "9.9.11";
  mock.timers.tick(600_000);
  assert.equal(await offered(), "9.9.11", "asked every 10 minutes too");
  assert.equal(await restart("1.0.0"), null, "back at the page's own version: nothing to reload");
  mock.timers.reset();
});
