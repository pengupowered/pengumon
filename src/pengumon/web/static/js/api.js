// The page's one way to ask the server: every request of the page goes through `request` (an eslint rule keeps a raw
// `fetch` out of the other modules). It does the parts every call site used to repeat:
//   - JSON in and out (`json` is stringified, the answer is parsed),
//   - the error the server sends, FastAPI's `detail` (a string, or a list of {loc, msg} for a 422), as `detail` and
//     through `detailText`,
//   - the sign-in rule: a 401 that carries `WWW-Authenticate: Bearer realm=...` (homeguard's refusal of a sign-in that
//     ended while the page was open) sends the page to the sign-in page, once. session.js owns the rule and applies it to
//     window.fetch, which `request` calls; importing it here makes sure it is in place. Other 401s do nothing.
// It never decides what a status means: each caller still says what it shows on a 403, 404, 409, 422 or 429.

import './session.js';

// A FastAPI `detail` as one sentence: a string as it is, a 422 list as its messages, else the fallback.
export function detailText(detail, fallback) {
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail)) {
    const text = detail.map((d) => String((d && d.msg) || '').replace(/^Value error, /, '')).filter(Boolean).join(' · ');
    if (text) return text;
  }
  return fallback;
}

// What `getJson` throws for a refused answer: the message is "HTTP <status>", `status` and `detail` say the rest.
export class ApiError extends Error {
  constructor(status, detail) {
    super(`HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

// Asks the server and answers {ok, status, headers, data, detail}; a network failure throws, as fetch does.
//   json: a value sent as a JSON body (method defaults to POST); body + contentType: a body sent as it is (YAML text).
//   parse: 'json' (default), 'text', or false (the body of an accepted answer is not read: a DELETE, a 202).
//   data: the parsed body. An accepted answer that is not JSON throws, as `res.json()` did; with `lenient` it is {}.
//   A refused answer is always read, leniently ({} when it is not JSON, e.g. a proxy's page), and `detail` is its
//   `detail`. `cache`, `signal` and `headers` go to fetch.
export async function request(url, { method, json, body, contentType, headers, cache, signal, parse = 'json', lenient = false } = {}) {
  const opts = {}; // (a plain GET passes no method: the browser test's stubs tell a read from a write by it)
  if (method || json !== undefined || body !== undefined) opts.method = method || 'POST';
  const sent = { ...headers };
  if (json !== undefined) { opts.body = JSON.stringify(json); sent['Content-Type'] = 'application/json'; }
  else if (body !== undefined) { opts.body = body; if (contentType) sent['Content-Type'] = contentType; }
  if (Object.keys(sent).length) opts.headers = sent;
  if (cache) opts.cache = cache;
  if (signal) opts.signal = signal;
  const res = await fetch(url, opts);
  let data;
  if (!res.ok) data = await res.json().catch(() => ({}));
  else if (parse === 'text') data = await res.text();
  else if (parse) data = lenient ? await res.json().catch(() => ({})) : await res.json();
  return { ok: res.ok, status: res.status, headers: res.headers, data, detail: res.ok || !data ? undefined : data.detail };
}

// The parsed JSON of a GET; throws an ApiError ("HTTP 500") on a refused answer.
export async function getJson(url, options) {
  const r = await request(url, options);
  if (!r.ok) throw new ApiError(r.status, r.detail);
  return r.data;
}
