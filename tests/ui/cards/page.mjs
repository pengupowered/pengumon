// The card tests' half that runs in the page (run.mjs hands it to the browser; docs/testing.md, "Card tests").
// drawAll() puts one state of every card on the page, each in its real place; check() looks at what is on screen.

import { check, nameOf } from "../kit/check.mjs";
import { EXTREMES } from "./extremes.mjs";

const root = [...document.scripts].find((s) => s.src.endsWith("/js/main.js")).src.replace("js/main.js", "");
const { kit } = await import(`${root}js/cards.js`);
const themes = await import(`${root}js/themes.js`);
const load = (path) => import(root + path);
const frames = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
const cards = new Map(); // panel id -> { section, card, body, pristine, standard, states }
let mounted = [];

export const looks = () => JSON.parse(document.documentElement.dataset.looks).map((l) => l.id);

// files: { <panel id>: <the module exporting fixture(), from static/> }. Returns the states each card has.
export async function prepare(files) {
  for (const [panel, file] of Object.entries(files)) {
    const section = document.querySelector(`[data-panel="${panel}"]`);
    if (!section.querySelector(".panel-b")) section.append(section.querySelector("template").content.cloneNode(true)); // a device card
    const body = section.querySelector(".panel-b");
    const { fixture } = await load(file);
    const extremes = await Promise.all(Object.entries(EXTREMES[panel] ?? {}).map(async ([name, make]) => [name, await make(load)]));
    cards.set(panel, {
      section, card: body.closest(".panel"), body, pristine: body.cloneNode(true), standard: (await load(`panels/${panel}/view.js`)).default,
      states: [["sample", fixture], ...(fixture.variants ?? []).map((make, i) => [`variant ${i + 1}`, make]), ...extremes.map(([name, vm]) => [name, () => vm])],
    });
    section.hidden = false;
    section.classList.remove("loading");
    cards.get(panel).card.hidden = false;
  }
  return Object.fromEntries([...cards].map(([panel, c]) => [panel, c.states.map(([name]) => name)]));
}

export async function wear(look) {
  if ((document.documentElement.dataset.look || "default") === look) return;
  const worn = new Promise((r) => document.addEventListener("themechange", r, { once: true }));
  themes.setLook(look);
  await worn;
}

// The places of a card's own markup that its view fills (the standard view; a theme's own view makes its body itself).
const SLOTS = "[id]:not(canvas), [data-f]:not(canvas)";

// What a body shows, its charts included: the same before and after update() means the view ignored its data.
const picture = (body) => body.innerHTML + [...body.querySelectorAll("canvas")].map((c) => (c.width ? c.toDataURL() : "")).join();

// The bar over the page that offers a new version (js/update-bar.js shows it): across the page, readable, its buttons inside.
export function updateBar() {
  const bar = document.getElementById("updateBar");
  bar.querySelector("[data-f=version]").textContent = "9.99.99";
  bar.hidden = false;
  const r = bar.getBoundingClientRect();
  const { backgroundColor, color } = getComputedStyle(bar);
  const problems = check(bar, bar);
  const room = document.documentElement.clientWidth;
  if (r.width < room * 0.7 || r.right > room + 1 || r.left < -1 || r.height < 30) problems.push(`is ${Math.round(r.width)} x ${Math.round(r.height)} px`);
  if (backgroundColor === color || backgroundColor === "rgba(0, 0, 0, 0)") problems.push(`has no colors of its own (${color} on ${backgroundColor})`);
  for (const b of bar.querySelectorAll("button")) if (b.getBoundingClientRect().right > r.right + 1) problems.push(`${nameOf(b)} sticks out`);
  bar.hidden = true;
  return problems.map((p) => `the update bar ${p}`);
}

// Draws state number n of every card that has one, and checks them. Returns { drawn, problems }.
export async function drawAll(look, n) {
  const problems = [];
  for (const undo of mounted) undo();
  mounted = [];
  const shown = [...cards].filter(([, c]) => c.states[n]);
  for (const [panel, c] of shown) {
    const [state, make] = c.states[n];
    try {
      const url = themes.lookInfo(look).views?.[panel];
      const view = url ? await themes.loadView(url) : c.standard;
      const body = c.pristine.cloneNode(view === c.standard); // (a theme's own view starts from an empty body, js/cards.js)
      body.dataset.view = url ? look : "standard";
      body.hidden = false;
      c.body.replaceWith(body);
      c.body = body;
      const vm = make();
      const slots = [...body.querySelectorAll(SLOTS)].filter((e) => !e.textContent.trim() && !e.querySelector("svg, img, canvas"));
      const inst = view.mount(body, { panel, look, card: c.card, section: c.section, std: c.standard, kit, vm: () => vm }) ?? {};
      mounted.push(() => inst.unmount?.());
      const before = picture(body);
      inst.update?.(vm, undefined);
      const empty = [...slots.filter((e) => body.contains(e) && !e.childNodes.length), ...body.querySelectorAll(".skel")].filter((e) => !e.closest("[hidden]")); // (.skel: a loading placeholder)
      if (empty.length) problems.push(`${panel} (${state}): never filled: ${empty.map(nameOf).join(", ")}`);
      if (picture(body) === before) problems.push(`${panel} (${state}): its data changed nothing on the card`);
    } catch (e) {
      problems.push(`${panel} (${state}): ${e.message}`);
    }
  }
  await frames();
  for (const [panel, c] of shown) problems.push(...check(c.card, c.body).map((p) => `${panel} (${c.states[n][0]}): ${p}`));
  return { drawn: shown.map(([panel]) => panel), problems };
}
