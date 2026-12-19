// What is wrong with a card as it is drawn: check(card, body) returns the problems in words, none when all is well. It runs in
// the page (a card test, or a browser step that hands it over), so it uses the page's globals only and imports nothing.

// The part of a box that can be seen: cut by every ancestor (and the element itself) that clips or scrolls.
function seen(box, element, card) {
  let { left, right, top, bottom } = box;
  for (let e = element; e && e !== card.parentElement; e = e.parentElement) {
    const style = getComputedStyle(e);
    if (style.overflowX === "visible" && style.overflowY === "visible") continue;
    const r = e.getBoundingClientRect();
    if (style.overflowX !== "visible") { left = Math.max(left, r.left); right = Math.min(right, r.right); }
    if (style.overflowY !== "visible") { top = Math.max(top, r.top); bottom = Math.min(bottom, r.bottom); }
  }
  return { left, right, top, bottom, width: right - left, height: bottom - top };
}

export const nameOf = (e) => `${e.tagName.toLowerCase()}${e.classList.length ? `.${e.classList[0]}` : ""}`;

export function check(card, body) {
  const problems = [];
  const edge = card.getBoundingClientRect();
  if (!edge.width || !edge.height) return ["is not shown"];
  if (!body.textContent.trim()) problems.push("shows no text");

  // nothing sticks out of the card's sides. The card may clip what sticks out (the text is then cut off), so its own
  // clipping does not count here; a scroller or an ellipsis inside it does.
  const out = [...body.querySelectorAll("*")].map((e) => [e, seen(e.getBoundingClientRect(), e.parentElement, body)])
    .filter(([, r]) => r.width > 0 && r.height > 0 && (r.right > edge.right + 1 || r.left < edge.left - 1));
  if (out.length) problems.push(`${out.length} parts stick out of the card, the first ${nameOf(out[0][0])} by ${Math.round(Math.max(out[0][1].right - edge.right, edge.left - out[0][1].left))} px`);

  // nothing inside is cut off by a box that hides what does not fit (an ellipsis says that it cuts)
  const cut = [...body.querySelectorAll("*")].flatMap((e) => {
    const r = e.getBoundingClientRect();
    const own = getComputedStyle(e);
    if (!r.width || !r.height || e.closest("svg *, .sr-only") || own.textOverflow === "ellipsis") return [];
    if (/hidden|clip/.test(own.overflowX) && e.scrollWidth > e.clientWidth + 1 && [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) return [`${nameOf(e)}'s own text by ${e.scrollWidth - e.clientWidth} px`];
    for (let p = e.parentElement; p && p !== card; p = p.parentElement) {
      const o = getComputedStyle(p);
      if (/auto|scroll/.test(o.overflowX)) return [];
      if (/hidden|clip/.test(o.overflowX)) return o.textOverflow !== "ellipsis" && r.right > p.getBoundingClientRect().right + 1 ? [`${nameOf(e)} by ${Math.round(r.right - p.getBoundingClientRect().right)} px`] : [];
    }
    return [];
  });
  if (cut.length) problems.push(`${cut.length} parts are cut off, the first ${cut[0]}`);

  // no text runs into other text
  const texts = [];
  const walk = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const node = walk.currentNode;
    const parent = node.parentElement;
    if (!node.data.trim() || parent.closest("svg, select, .sr-only, [aria-hidden=true]") || getComputedStyle(parent).visibility === "hidden") continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const line of range.getClientRects()) {
      const r = seen(line, parent, card);
      if (r.width > 1 && r.height > 1) texts.push({ node, r, words: node.data.trim().slice(0, 30) });
    }
  }
  const hits = [];
  texts.forEach((a, i) => texts.slice(i + 1).forEach((b) => {
    if (a.node === b.node) return;
    const wide = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
    const high = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
    if (wide > 2 && high > Math.min(a.r.height, b.r.height) / 2) hits.push(`"${a.words}" and "${b.words}"`);
  }));
  if (hits.length) problems.push(`text runs into text: ${hits[0]}${hits.length > 1 ? ` (and ${hits.length - 1} more)` : ""}`);

  // the labels of a chart's time axis keep apart: each is centered on its tick, as wide as the theme's font makes it
  for (const canvas of body.querySelectorAll("canvas")) {
    const x = window.Chart?.getChart(canvas)?.scales.x;
    if (!x || !x.options.display || !x.options.ticks.display || x.labelRotation) continue;
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = window.Chart.helpers.toFont(x.options.ticks.font).string;
    const spots = x.ticks.map((t, k) => [x.getPixelForTick(k), ctx.measureText(String(t.label)).width / 2, t.label]).filter(([, half]) => half);
    for (let k = 1; k < spots.length; k++) {
      const gap = spots[k][0] - spots[k][1] - (spots[k - 1][0] + spots[k - 1][1]);
      if (gap < 2) { problems.push(`a chart's time labels are ${Math.round(gap)} px apart: "${spots[k - 1][2]}" and "${spots[k][2]}"`); break; }
    }
  }

  // a chart has something drawn on it
  for (const canvas of body.querySelectorAll("canvas")) {
    if (!canvas.width || !canvas.height || !canvas.getBoundingClientRect().width) continue;
    if (!canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data.some((v, i) => i % 4 === 3 && v)) problems.push("a chart is blank");
  }
  return problems;
}
