// The least of a web page that the dashboard's modules touch while they are imported, so that plain Node can import them:
//   import { dashboard } from "./page-stub.mjs";   (first, before the module under test: await dashboard("js/format.js"))
// It is not a page: nothing is drawn, found or fetched. What needs one is a card test or a browser step (docs/testing.md,
// "Which kind of UI test"). The stand-in itself is the kit's (kit/stand-in.mjs); here is what Pengumon's server writes into its page.
import { answered, livePage, press, serve, standIn } from "../kit/stand-in.mjs";

export { answered, livePage, press, serve };

standIn({ url: "http://pengumon.test/", html: { dataset: { looks: "[]" } }, body: { dataset: { layout: "{}", modules: "{}", sources: "{}", settings: "{}" } } });

globalThis.Chart = class {
  static defaults = { font: {}, plugins: { legend: {}, tooltip: {} }, scales: {}, elements: {} };
  static register() {}
  static getChart() {}
};

// A module of the dashboard, by its path under static/: await dashboard("panels/services/model.js")
export const dashboard = (path) => import(new URL(`../../../src/pengumon/web/static/${path}`, import.meta.url).href);
