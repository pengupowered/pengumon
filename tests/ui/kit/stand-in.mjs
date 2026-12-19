// The least of a web page that a dashboard's modules touch while they are imported, so that plain Node can import and test
// them (node --test). It draws, finds and fetches nothing; what needs that is a card test or a browser step. The app's
// page-stub.mjs calls standIn() with its own address and data, before any module under test is imported.
const nothing = () => {};
const turn = setImmediate; // (kept from before a test's mock timers)

export const element = (more = {}) => ({
  dataset: {}, style: {}, hidden: false,
  classList: { contains: () => false, add: nothing, remove: nothing, toggle: nothing },
  append: nothing, appendChild: (child) => child, replaceChildren: nothing, remove: nothing,
  addEventListener: nothing, removeEventListener: nothing,
  setAttribute: nothing, getAttribute: () => null, hasAttribute: () => false,
  querySelector: () => null, querySelectorAll: () => [], ...more,
});

const storage = () => {
  const kept = new Map();
  return { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, String(v)), removeItem: (k) => kept.delete(k), clear: () => kept.clear() };
};

// document and window hear and fire events for real. forget(): a new page, so the modules of an earlier test hear nothing more.
let events;
const queries = [];
export const forget = () => { events = { document: new EventTarget(), window: new EventTarget() }; queries.length = 0; };
forget();
const heard = (name) => Object.fromEntries(["addEventListener", "removeEventListener", "dispatchEvent"].map((f) => [f, (...args) => events[name][f](...args)]));

// What the system answers to a media query; setMedia() changes one, as the system does.
const media = {};
export function setMedia(query, matches) {
  media[query] = matches;
  for (const q of queries) if (q.media === query) q.dispatchEvent(new Event("change"));
}

// What the server writes into the page's <meta>s: meta["app-timezone"] = "UTC" before the module that reads it is imported
export const meta = {};

// The server: answer(path, options, query) returns {status, body, headers} (body: an object sent as JSON, or text) for every
// request, from now to the next call. Without one a request fails, as with no network.
let answers = () => { throw new TypeError("no server in this test"); };
export const serve = (answer) => { answers = answer; };

// url: the page's address. html, body: more of those two elements (the data the server writes on them).
export function standIn({ url, html = {}, body = {} }) {
  Object.assign(globalThis, {
    window: globalThis,
    document: { ...element(), ...heard("document"), documentElement: element(html), body: element(body), head: element(), createElement: () => element(), createElementNS: () => element(),
      getElementById: () => null,
      querySelector: (selector) => { const name = /^meta\[name="([\w-]+)"\]$/.exec(selector)?.[1]; return name in meta ? { content: meta[name] } : null; } },
    location: new URL(url),
    history: { replaceState: nothing, pushState: nothing },
    localStorage: storage(), sessionStorage: storage(),
    ...heard("window"),
    matchMedia: (query) => { const q = new EventTarget(); Object.defineProperty(q, "matches", { get: () => Boolean(media[query]) }); q.media = query; queries.push(q); return q; },
    requestAnimationFrame: (f) => setTimeout(() => f(performance.now()), 0),
    cancelAnimationFrame: (id) => clearTimeout(id),
    getComputedStyle: () => ({ getPropertyValue: () => "" }),
    Element: class { constructor(dataset) { this.dataset = dataset; } closest() { return this; } getAttribute() { return this.dataset.action; } },
    fetch: async (address, options = {}) => {
      const { pathname, searchParams } = new URL(String(address), location.href);
      const { status = 200, body: sent = {}, headers = {} } = await answers(pathname, options, searchParams);
      return new Response(typeof sent === "string" ? sent : JSON.stringify(sent), { status, headers });
    },
  });
}

// A page that can be written in: each id gets an element that keeps what is set on it, and one element per selector below it
// (the same one each time). Returns the elements by id. Called before the module under test is imported.
export function livePage(...ids) {
  forget();
  const parts = new Map();
  const part = (e) => ({ ...e, textContent: "", innerHTML: "", querySelector(selector) {
    const key = `${e.id} ${selector}`;
    if (!parts.has(key)) parts.set(key, part({ ...element(), id: key }));
    return parts.get(key);
  } });
  const byId = Object.fromEntries(ids.map((id) => [id, part({ ...element(), id })]));
  document.getElementById = (id) => byId[id] ?? null;
  return byId;
}

// Presses the button with this data-action, as a click on the page does.
export function press(action, dataset = {}) {
  const event = new Event("click");
  Object.defineProperty(event, "target", { value: new Element({ ...dataset, action }) });
  document.dispatchEvent(event);
}

// Lets what is already answered, or waits for an import, run; no clock moves.
export const answered = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => turn(r)); };
