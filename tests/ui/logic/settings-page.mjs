// The Settings page's state for the logic tests: the server's real schema (tests/test_ui_logic.py writes it), every
// setting at its standard value unless `stored` says otherwise.
import { readFileSync } from "node:fs";
import { dashboard } from "./page-stub.mjs";

export const schema = JSON.parse(readFileSync(process.env.PENGUMON_SETTINGS_SCHEMA, "utf8"));
const store = await dashboard("dialogs/settings/store.js");

// Opens the page: `stored` {key: value}, `env` [keys set by the environment], `lists` {name: items}; the rest as GET /api/settings.
export function open({ stored = {}, env = [], lists = {}, ...server } = {}) {
  const values = Object.fromEntries(schema.settings.map((s) => [s.key, {
    value: stored[s.key] ?? s.default, stored: stored[s.key] ?? null, source: env.includes(s.key) ? "env" : s.key in stored ? "stored" : "default",
  }]));
  const all = Object.fromEntries(Object.entries(schema.lists).map(([name, l]) => [name, { set: name in lists, items: lists[name] ?? l.default_items, errors: {} }]));
  store.clearDraft();
  store.load(schema, { revision: 1, values, lists: all, secrets: {}, can_edit: true, ...server });
  return store;
}

// The markup's text: tags gone, one space between words.
export const text = (html) => html.replace(/<[^>]*>/g, " ").replace(/&#0?39;/g, "'").replace(/&quot;/g, '"').replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
