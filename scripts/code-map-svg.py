#!/usr/bin/env python3
"""Draws the diagrams of docs/code-map.md: the SVG files in docs/images/code-map/.

    python3 scripts/code-map-svg.py            write every diagram
    python3 scripts/code-map-svg.py 09 d13     only the diagrams whose file name or function name contains one of these
    python3 scripts/code-map-svg.py --check    write nothing; exit 1 when a file differs from what this script draws

Standard library only, and nothing is fetched or sent. Each diagram is one function below (decorated with @diagram) that
places boxes and edges by hand with the drawing kit in the first half of this file: packages (tabbed folders), classes
(name / attributes / operations), notes, edges (inheritance, realization, composition, aggregation, dependency,
association, entity-relationship ends) and sequence diagrams (lifelines, activation bars, numbered messages, frames).
The images are self-contained: a system font stack, presentation attributes only, no scripts, fonts or links, and an
explicit white background rectangle so they read the same on a light and a dark page.

Every box, name and arrow in a diagram was checked against the code when it was drawn (docs/code-map.md says how, and what a
change to the code should update). A change to the code that a diagram shows means editing its function here and running this
script again; a message that no longer matches the code is a bug in the documentation. The package diagram is derived from
the real imports (`ast` over src/pengumon, TYPE_CHECKING imports left out); the table sketches are read from a database
that `pengumon.db.migrations.migrate` has just built.
"""

import html
import math
import os
import sys

SANS = "'Segoe UI', Roboto, 'Helvetica Neue', Arial, system-ui, -apple-system, sans-serif"
MONO = "Menlo, Consolas, 'DejaVu Sans Mono', 'Liberation Mono', 'Courier New', monospace"

INK = "#1f2328"
MUTED = "#4b5563"
LINE = "#374151"
BG = "#ffffff"
PKG_FILL, PKG_STROKE = "#eef3fb", "#5b7aa8"
CLS_HEAD, CLS_STROKE = "#e6eefb", "#3d5170"
PROTO_HEAD = "#ece6fa"
ENUM_HEAD = "#e4f3ea"
EXT_HEAD = "#f0f0f0"
NOTE_FILL, NOTE_STROKE = "#fff8d6", "#b59f33"
BAND_FILL, BAND_STROKE = "#fafbfc", "#b8c0cc"
HI_FILL = "#fdeede"  # a highlighted participant or node

WARNINGS = []


def tw(s, size=12, mono=False, bold=False):
    """Estimated width of `s` in px (system fonts differ; the estimate errs wide)."""
    if mono:
        return len(s) * size * 0.61
    total = 0.0
    for ch in s:
        if ch in "il.,'!|:;`":
            total += 0.30
        elif ch in "frtj()[]{}- ":
            total += 0.38
        elif ch in "mwMW@":
            total += 0.90
        elif ch.isupper() or ch in "0123456789#%&_+=<>~/\\*":
            total += 0.66
        else:
            total += 0.56
    return total * size * (1.07 if bold else 1.0) * 1.03


class Box:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    def top(self, f=0.5):
        return (self.x + self.w * f, self.y)

    def bottom(self, f=0.5):
        return (self.x + self.w * f, self.y + self.h)

    def left(self, f=0.5):
        return (self.x, self.y + self.h * f)

    def right(self, f=0.5):
        return (self.x + self.w, self.y + self.h * f)

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2


def _f(n):
    return f"{n:.1f}".rstrip("0").rstrip(".")


def _pts(points):
    return " ".join(f"{_f(x)},{_f(y)}" for x, y in points)


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy) or 1.0
    return dx / d, dy / d


class Canvas:
    def __init__(self, name, width, height, title, desc):
        self.name, self.w, self.h = name, width, height
        self.title, self.desc = title, desc
        self.el = []

    # ---- primitives ------------------------------------------------------------------------------------------
    def add(self, s):
        self.el.append(s)

    def rect(self, x, y, w, h, fill=BG, stroke=LINE, sw=1.2, dash=None, rx=0):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        r = f' rx="{rx}"' if rx else ""
        self.add(f'<rect x="{_f(x)}" y="{_f(y)}" width="{_f(w)}" height="{_f(h)}"{r} fill="{fill}" stroke="{stroke}" '
                 f'stroke-width="{sw}"{d}/>')

    def line(self, x1, y1, x2, y2, stroke=LINE, sw=1.2, dash=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{_f(x1)}" y1="{_f(y1)}" x2="{_f(x2)}" y2="{_f(y2)}" stroke="{stroke}" stroke-width="{sw}"{d}/>')

    def poly(self, pts, fill="none", stroke=LINE, sw=1.2, dash=None, closed=False):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        tag = "polygon" if closed else "polyline"
        self.add(f'<{tag} points="{_pts(pts)}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" '
                 f'stroke-linejoin="round"{d}/>')

    def text(self, x, y, s, size=12, anchor="start", bold=False, fill=INK, mono=False, italic=False, halo=False,
             rotate=None):
        fam = MONO if mono else SANS
        extra = ' font-weight="700"' if bold else ""
        extra += ' font-style="italic"' if italic else ""
        if halo:
            extra += f' stroke="{BG}" stroke-width="4" stroke-linejoin="round" paint-order="stroke"'
        if rotate:
            extra += f' transform="rotate({rotate} {_f(x)} {_f(y)})"'
        self.add(f'<text x="{_f(x)}" y="{_f(y)}" font-family="{fam}" font-size="{size}" text-anchor="{anchor}" '
                 f'fill="{fill}"{extra}>{html.escape(s, quote=False)}</text>')

    def lines(self, x, y, items, size=12, lh=16, **kw):
        for i, s in enumerate(items):
            self.text(x, y + i * lh, s, size=size, **kw)
        return y + len(items) * lh

    # ---- UML shapes -------------------------------------------------------------------------------------------
    def pkg(self, x, y, w, h, label, sub=(), fill=PKG_FILL, stroke=PKG_STROKE, dash=None, size=12, sub_size=11,
            mono_sub=False):
        """A package: a tabbed folder. (x, y, w, h) is the whole figure; the returned Box is its body."""
        tab_w = max(54, tw(label, size, bold=True) + 18)
        tab_h = 19
        self.rect(x, y, tab_w, tab_h + 1, fill=fill, stroke=stroke, dash=dash)
        self.rect(x, y + tab_h, w, h - tab_h, fill=fill, stroke=stroke, dash=dash)
        self.rect(x + 1.2, y + tab_h - 0.6, tab_w - 2.4, 2.4, fill=fill, stroke="none", sw=0)  # joins tab and body
        self.text(x + 9, y + 14, label, size=size, bold=True)
        body = Box(x, y + tab_h, w, h - tab_h)
        ty = body.y + 16
        for s in sub:
            if tw(s, sub_size, mono=mono_sub) > w - 14:
                WARNINGS.append(f"{self.name}: package {label!r} line too wide: {s!r}")
            self.text(x + 8, ty, s, size=sub_size, fill=MUTED, mono=mono_sub)
            ty += sub_size + 4
        return body

    def cls(self, x, y, name, attrs=(), methods=(), stereo=None, w=None, kind="class", min_w=0, italic=False, size=11,
            fill=None):
        """A class: name / attributes / operations. Returns the Box. kind: class, protocol, enum, external, plain."""
        head = {"class": CLS_HEAD, "protocol": PROTO_HEAD, "enum": ENUM_HEAD, "external": EXT_HEAD,
                "plain": CLS_HEAD}[kind]
        if fill:
            head = fill
        lh = size + 4.5
        name_h = 24 + (13 if stereo else 0)
        widest = max([tw(name, 13, bold=True) + 22] + ([tw(stereo, 11) + 22] if stereo else [])
                     + [tw(s, size, mono=True) + 16 for s in list(attrs) + list(methods)] + [min_w])
        if w is not None and w < widest - 4:
            WARNINGS.append(f"{self.name}: class {name!r} forced to {w}px but needs about {widest:.0f}")
        w = w or math.ceil(widest / 2) * 2
        attr_h = max(10, 10 + lh * len(attrs)) if (attrs or methods) else 0
        meth_h = max(10, 10 + lh * len(methods)) if methods else (0 if not attrs else 0)
        if attrs and not methods:
            meth_h = 0
        h = name_h + attr_h + meth_h
        dash = "5 3" if kind == "external" else None
        self.rect(x, y, w, h, fill=BG, stroke=CLS_STROKE, sw=1.3, dash=dash)
        self.rect(x, y, w, name_h, fill=head, stroke=CLS_STROKE, sw=1.3, dash=dash)
        cy = y + 17
        if stereo:
            self.text(x + w / 2, cy, stereo, size=11, anchor="middle", fill=MUTED)
            cy += 13
        self.text(x + w / 2, cy, name, size=13, anchor="middle", bold=True, italic=italic)
        yy = y + name_h
        if attrs or methods:
            for i, a in enumerate(attrs):
                self.text(x + 8, yy + 5 + lh * (i + 1) - 4.5, a, size=size, mono=True)
            yy += attr_h
        if methods:
            self.line(x, yy, x + w, yy, stroke=CLS_STROKE, sw=1.1)
            for i, m in enumerate(methods):
                self.text(x + 8, yy + 5 + lh * (i + 1) - 4.5, m, size=size, mono=True)
        return Box(x, y, w, h)

    def note(self, x, y, items, w=None, size=11, lh=15, bold_first=False):
        """A note: a folded-corner box of text lines. Returns the Box."""
        w = w or math.ceil(max(tw(s, size) for s in items) + 22)
        h = lh * len(items) + 14
        c = 11
        self.poly([(x, y), (x + w - c, y), (x + w, y + c), (x + w, y + h), (x, y + h)], fill=NOTE_FILL, stroke=NOTE_STROKE,
                  closed=True)
        self.poly([(x + w - c, y), (x + w - c, y + c), (x + w, y + c)], fill="#f1e49a", stroke=NOTE_STROKE)
        for i, s in enumerate(items):
            self.text(x + 9, y + 18 + lh * i, s, size=size, bold=(bold_first and i == 0))
        return Box(x, y, w, h)

    def band(self, x, y, w, h, label):
        self.rect(x, y, w, h, fill=BAND_FILL, stroke=BAND_STROKE, dash="7 4", rx=6)
        self.text(x + 10, y + 16, label, size=11, bold=True, fill=MUTED)

    def title_bar(self, text, sub=None):
        self.text(20, 28, text, size=17, bold=True)
        if sub:
            self.text(20, 47, sub, size=12, fill=MUTED)

    def legend(self, x, y, entries):
        """entries: (kind, text). A row of sample edges with their names."""
        cx = x
        for kind, label in entries:
            self.edge([(cx, y), (cx + 46, y)], kind)
            self.text(cx + 54, y + 4, label, size=11, fill=MUTED)
            cx += 54 + tw(label, 11) + 26

    # ---- edges -------------------------------------------------------------------------------------------------
    def edge(self, pts, kind="assoc", label=None, at=None, anchor="middle", dy=-5, start=None, end=None, sw=1.3,
             label_size=11):
        """A polyline with UML ends. kind: inherit, realize, compose, aggregate, depend, assoc, plain, many, one
        (ER ends are given as start=/end= : 'many', 'one', 'zero-one', 'zero-many'). Heads go on the last point
        (inherit, realize, depend, assoc) or the first (compose, aggregate)."""
        pts = [tuple(p) for p in pts]
        dashed = kind in ("realize", "depend")
        dash = "6 4" if dashed else None
        draw = list(pts)
        if kind in ("inherit", "realize"):
            u = _unit(pts[-2], pts[-1])
            tip = pts[-1]
            base = (tip[0] - u[0] * 13, tip[1] - u[1] * 13)
            draw[-1] = base
            n = (-u[1], u[0])
            tri = [tip, (base[0] + n[0] * 7, base[1] + n[1] * 7), (base[0] - n[0] * 7, base[1] - n[1] * 7)]
            self.poly(draw, stroke=LINE, sw=sw, dash=dash)
            self.poly(tri, fill=BG, stroke=LINE, sw=sw, closed=True)
        elif kind in ("depend", "assoc"):
            u = _unit(pts[-2], pts[-1])
            tip = pts[-1]
            n = (-u[1], u[0])
            a = (tip[0] - u[0] * 11 + n[0] * 5.5, tip[1] - u[1] * 11 + n[1] * 5.5)
            b = (tip[0] - u[0] * 11 - n[0] * 5.5, tip[1] - u[1] * 11 - n[1] * 5.5)
            self.poly(draw, stroke=LINE, sw=sw, dash=dash)
            self.poly([a, tip, b], stroke=LINE, sw=sw)
        elif kind in ("compose", "aggregate"):
            u = _unit(pts[1], pts[0])  # pointing out of the line, toward the whole
            s = pts[0]
            w_ = (-u[0], -u[1])
            n = (-w_[1], w_[0])
            mid = (s[0] + w_[0] * 8, s[1] + w_[1] * 8)
            far = (s[0] + w_[0] * 16, s[1] + w_[1] * 16)
            dia = [s, (mid[0] + n[0] * 5.5, mid[1] + n[1] * 5.5), far, (mid[0] - n[0] * 5.5, mid[1] - n[1] * 5.5)]
            draw[0] = far
            self.poly(draw, stroke=LINE, sw=sw)
            self.poly(dia, fill=(LINE if kind == "compose" else BG), stroke=LINE, sw=sw, closed=True)
        else:
            self.poly(draw, stroke=LINE, sw=sw)
        if start:
            self._er_end(pts[0], pts[1], start)
        if end:
            self._er_end(pts[-1], pts[-2], end)
        if label:
            if at is None:
                # the middle of the longest segment
                best = max(range(len(pts) - 1), key=lambda i: math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]))
                at = ((pts[best][0] + pts[best + 1][0]) / 2, (pts[best][1] + pts[best + 1][1]) / 2)
            items = label if isinstance(label, (list, tuple)) else [label]
            for i, s in enumerate(items):
                self.text(at[0], at[1] + dy + i * (label_size + 3), s, size=label_size, anchor=anchor, halo=True, fill=INK)

    def _er_end(self, tip, toward, kind):
        """Entity-relationship line ends (crow's foot notation) at `tip`, the line leaving toward `toward`."""
        u = _unit(tip, toward)
        n = (-u[1], u[0])

        def at(d, o=0.0):
            return (tip[0] + u[0] * d + n[0] * o, tip[1] + u[1] * d + n[1] * o)

        if kind in ("many", "zero-many"):
            apex = at(11)
            for o in (-6, 0, 6):
                self.line(*apex, *at(0, o), sw=1.3)
        if kind in ("one", "zero-one"):
            a, b = at(8, -6), at(8, 6)
            self.line(*a, *b, sw=1.4)
            if kind == "one":
                a, b = at(12, -6), at(12, 6)
                self.line(*a, *b, sw=1.4)
        if kind in ("many", "zero-many"):
            if kind == "zero-many":
                c = at(18)
                self.add(f'<circle cx="{_f(c[0])}" cy="{_f(c[1])}" r="4" fill="{BG}" stroke="{LINE}" stroke-width="1.3"/>')
        if kind == "zero-one":
            c = at(16)
            self.add(f'<circle cx="{_f(c[0])}" cy="{_f(c[1])}" r="4" fill="{BG}" stroke="{LINE}" stroke-width="1.3"/>')

    # ---- output -------------------------------------------------------------------------------------------------
    def svg(self):
        head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_f(self.w)} {_f(self.h)}" width="{_f(self.w)}" '
                f'height="{_f(self.h)}" role="img" aria-labelledby="t d">\n'
                f'<title id="t">{html.escape(self.title)}</title>\n<desc id="d">{html.escape(self.desc)}</desc>\n'
                f'<rect x="0" y="0" width="{_f(self.w)}" height="{_f(self.h)}" fill="{BG}"/>\n')
        return head + "\n".join(self.el) + "\n</svg>\n"


class Seq:
    """A sequence diagram on a Canvas: participants across the top, lifelines, activation bars, numbered messages."""

    def __init__(self, c, participants, x0=40, x1=None, top=70, head_h=44, highlight=()):
        """participants: list of (key, label, sublabel) ; spaced evenly between x0 and x1 (the lifeline x's)."""
        self.c = c
        self.keys = [p[0] for p in participants]
        n = len(participants)
        x1 = x1 if x1 is not None else c.w - 40
        self.gap = (x1 - x0) / max(1, n - 1) if n > 1 else 0
        self.x = {}
        self.top, self.head_h = top, head_h
        self.y = top + head_h + 22
        self.n = 0
        self.open = {}   # key -> list of start y
        self.bars = []   # (key, depth, y0, y1)
        self.depth = {k: 0 for k in self.keys}
        self.frames = []
        for i, (k, label, sub) in enumerate(participants):
            cx = x0 + self.gap * i if n > 1 else (x0 + x1) / 2
            self.x[k] = cx
            width = max(tw(label, 12, bold=True) + 20, tw(sub, 10, mono=True) + 14 if sub else 0, 84)
            width = min(width, self.gap - 8 if n > 1 else width)
            if tw(label, 12, bold=True) + 12 > width:
                WARNINGS.append(f"{c.name}: participant {label!r} too wide for its slot")
            c.rect(cx - width / 2, top, width, head_h, fill=(HI_FILL if k in highlight else CLS_HEAD), stroke=CLS_STROKE, sw=1.3)
            c.text(cx, top + 18, label, size=12, anchor="middle", bold=True)
            if sub:
                c.text(cx, top + 34, sub, size=10, anchor="middle", mono=True, fill=MUTED)
        self._pending = []  # drawn at finish (behind the messages): lifelines, bars and frames
        self._insert_at = len(c.el)

    def gapy(self, d=22):
        self.y += d

    def _edge_x(self, k, toward_right):
        """x where a message leaves or lands on k's lifeline: the edge of its activation bar facing the other side."""
        d = self.depth[k]
        if d == 0:
            return self.x[k]
        return self.x[k] + 4 * (d - 1) + (4 if toward_right else -4)

    def msg(self, a, b, label, kind="call", activate=False, deactivate=False, extra=0):
        """One message from participant a to b. kind: call (solid, filled head), ret (dashed, open head), async (solid,
        open head). `label` may be a list of lines. Numbered unless kind == 'ret'. `activate`: b's activation bar starts
        here; `deactivate`: a's bar ends here (a return)."""
        c = self.c
        items = list(label) if isinstance(label, (list, tuple)) else [label]
        if kind != "ret":
            self.n += 1
            items[0] = f"{self.n}  {items[0]}"
        lh = 13
        self.y += lh * (len(items) - 1) + 6 + extra
        if a == b:
            if activate:
                self.depth[b] += 1
                self.open.setdefault(b, []).append((self.y - 6, self.depth[b]))
            return self._self(a, items)
        right = self.x[b] > self.x[a]
        if activate:
            self.depth[b] += 1
            self.open.setdefault(b, []).append((self.y - 6, self.depth[b]))
        sa = self._edge_x(a, right)
        sb = self._edge_x(b, not right)
        dash = "6 4" if kind == "ret" else None
        u = 1 if right else -1
        c.line(sa, self.y, sb - u * (9 if kind == "call" else 0), self.y, dash=dash, sw=1.3)
        if kind == "call":
            c.poly([(sb, self.y), (sb - u * 10, self.y - 4.5), (sb - u * 10, self.y + 4.5)], fill=LINE, stroke=LINE, closed=True)
        else:
            c.poly([(sb - u * 10, self.y - 4.5), (sb, self.y), (sb - u * 10, self.y + 4.5)], stroke=LINE, sw=1.3)
        span = abs(sb - sa)
        mx = (sa + sb) / 2
        for i, s in enumerate(items):
            wid = tw(s, 11) + 20
            if mx - wid / 2 < 4 or mx + wid / 2 > c.w - 4:
                WARNINGS.append(f"{c.name}: message label runs off the canvas: {s!r}")
            self._label(mx, self.y - 5 - 13 * (len(items) - 1 - i), s, kind != "ret" and i == 0, kind == "ret")
        if deactivate:
            self.end(a, dy=4)
        self.y += 16
        return self.y

    def _label(self, x, y, s, numbered, is_return=False):
        c = self.c
        if not numbered and not is_return:
            c.text(x, y, s, size=11, anchor="middle", halo=True)
        elif numbered:
            num, rest = s.split("  ", 1)
            total = tw(num, 11, bold=True) + 6 + tw(rest, 11)
            x0 = x - total / 2
            c.text(x0, y, num, size=11, bold=True, halo=True)
            c.text(x0 + tw(num, 11, bold=True) + 6, y, rest, size=11, halo=True)
        else:
            c.text(x, y, s, size=11, anchor="middle", halo=True, fill=MUTED, italic=True)

    def _self(self, a, items):
        c = self.c
        widest = max(tw(t, 11) for t in items) + 56
        left = self._edge_x(a, True) + widest > c.w - 6
        x = self._edge_x(a, not left)
        u = -1 if left else 1
        y0 = self.y
        h = 18
        c.poly([(x, y0), (x + u * 34, y0), (x + u * 34, y0 + h), (x + u * 10, y0 + h)], stroke=LINE, sw=1.3)
        c.poly([(x + u * 10, y0 + h - 4.5), (x, y0 + h), (x + u * 10, y0 + h + 4.5)], fill=LINE, stroke=LINE, closed=True)
        for i, s in enumerate(items):
            num, rest = (s.split("  ", 1) if s[:1].isdigit() and "  " in s else ("", s))
            tx = x + u * 42
            anchor = "end" if left else "start"
            if num and left:
                c.text(tx, y0 + 4 + 13 * i, f"{rest}", size=11, halo=True, anchor="end")
                c.text(tx - tw(rest, 11) - 6, y0 + 4 + 13 * i, num, size=11, bold=True, halo=True, anchor="end")
            elif num:
                c.text(tx, y0 + 4 + 13 * i, num, size=11, bold=True, halo=True)
                c.text(tx + tw(num, 11, bold=True) + 6, y0 + 4 + 13 * i, rest, size=11, halo=True)
            else:
                c.text(tx, y0 + 4 + 13 * i, rest, size=11, halo=True, anchor=anchor)
        self.y += h + 14 + 13 * (len(items) - 1)
        return self.y

    def begin(self, k, dy=-4):
        self.depth[k] += 1
        self.open.setdefault(k, []).append((self.y + dy, self.depth[k]))

    def end(self, k, dy=4):
        y0, d = self.open[k].pop()
        self.bars.append((k, d, y0, self.y + dy))
        self.depth[k] -= 1

    def note(self, over, items, w=None, size=11, dx=0):
        """A note over one or two participants (centered between them)."""
        c = self.c
        xs = [self.x[k] for k in ([over] if isinstance(over, str) else over)]
        cx = sum(xs) / len(xs) + dx
        width = w or max(tw(s, size) for s in items) + 22
        lh = 14
        h = lh * len(items) + 12
        self.y += 6
        c.poly([(cx - width / 2, self.y), (cx + width / 2 - 10, self.y), (cx + width / 2, self.y + 10), (cx + width / 2, self.y + h),
                (cx - width / 2, self.y + h)], fill=NOTE_FILL, stroke=NOTE_STROKE, closed=True)
        for i, s in enumerate(items):
            c.text(cx - width / 2 + 8, self.y + 16 + lh * i, s, size=size)
        self.y += h + 12

    def frame_begin(self, label, a, b, cond=""):
        self.frames.append((label, cond, a, b, self.y))
        self.y += 36

    def frame_else(self, text):
        label, cond, a, b, y0 = self.frames[-1]
        self.y += 6
        self._seps = getattr(self, "_seps", [])
        self._seps.append((len(self.frames), self.y, text, a, b))
        self.y += 32

    def frame_end(self):
        label, cond, a, b, y0 = self.frames.pop()
        self.y += 4
        x0, x1 = min(self.x[a], self.x[b]) - 30, max(self.x[a], self.x[b]) + 30
        self._pending.append(("frame", label, cond, x0, x1, y0, self.y, len(self.frames)))
        self.y += 8

    def finish(self, bottom_pad=26):
        c = self.c
        bottom = self.y + 6
        for k, stack in self.open.items():  # an activation never ended runs to the end of the diagram
            while stack:
                y0, d = stack.pop()
                self.bars.append((k, d, y0, self.y - 4))
        tail = c.el[self._insert_at:]
        del c.el[self._insert_at:]  # lifelines, bars and frames go behind the messages
        for k in self.keys:
            c.line(self.x[k], self.top + self.head_h, self.x[k], bottom, stroke="#6b7280", sw=1.1, dash="4 4")
        for k, d, y0, y1 in self.bars:
            x = self.x[k] - 4 + 4 * (d - 1)
            c.rect(x, y0, 8, y1 - y0, fill="#dbe7fb", stroke=CLS_STROKE, sw=1.1)
        for item in self._pending:
            _, label, cond, x0, x1, y0, y1, depth = item
            x0 += depth * 6
            x1 -= depth * 6
            c.rect(x0, y0, x1 - x0, y1 - y0, fill="none", stroke="#6b7280", sw=1.2)
            tab = tw(label, 11, bold=True) + 14
            c.poly([(x0, y0), (x0 + tab, y0), (x0 + tab, y0 + 12), (x0 + tab - 7, y0 + 18), (x0, y0 + 18)], fill="#eef0f3",
                   stroke="#6b7280", sw=1.2, closed=True)
            c.text(x0 + 6, y0 + 13, label, size=11, bold=True)
            if cond:
                c.text(x0 + tab + 8, y0 + 13, cond, size=11, fill=MUTED, italic=True, halo=True)
        for depth_, y, text, a, b in getattr(self, "_seps", []):
            xa, xb = min(self.x[a], self.x[b]) - 30, max(self.x[a], self.x[b]) + 30
            c.line(xa, y, xb, y, stroke="#6b7280", sw=1.1, dash="6 4")
            c.text(xa + 8, y + 12, text, size=11, fill=MUTED, italic=True)
        c.el.extend(tail)
        self.bottom = bottom
        return bottom + bottom_pad


def report():
    for w in WARNINGS:
        print("WARNING:", w, file=sys.stderr)
    return len(WARNINGS)


# ---------------------------------------------------------------------------------------------------------------------
# The diagrams
# ---------------------------------------------------------------------------------------------------------------------

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "docs", "images", "code-map")
ALL = []


def diagram(fn):
    ALL.append(fn)
    return fn


@diagram
def d01_packages():
    c = Canvas("01-packages", 1240, 800, "Pengumon packages and their imports",
               "A package diagram of src/pengumon in four layers: entry, interface, feature packages and foundation, "
               "with the imports between them.")
    c.title_bar("Packages of src/pengumon", "arrows are runtime imports between packages (ast over the source; imports under TYPE_CHECKING left out)")
    c.band(24, 66, 1192, 100, "ENTRY")
    c.band(24, 180, 1192, 96, "INTERFACE")
    c.band(24, 300, 1192, 200, "FEATURE PACKAGES (each is plugged in as a component, or used by one)")
    c.band(24, 520, 1192, 96, "FOUNDATION")
    W, H = 172, 62
    main = c.pkg(40, 90, 340, 66, "app root", ["main.py: create_app, COMPONENTS", "components.py, state.py (AppState)"])
    cli = c.pkg(720, 90, 190, 66, "cli", ["cli.py: pengumon run,", "restore, settings check"])
    web = c.pkg(240, 204, 172, 66, "web", ["pages, assets, themes,", "static/ (js, panels)"])
    api = c.pkg(470, 204, 172, 66, "api", ["api/<feature>.py routes,", "ROUTERS in router.py"])
    mcp = c.pkg(720, 204, 172, 66, "mcp", ["read-only tools,", "POST /mcp"])
    cols = [40 + 190 * i for i in range(6)]
    r1, r2 = 330, 416
    dev = c.pkg(cols[0], r1, W, H, "devices", ["Device, monitors,", "registry, summaries"])
    eng = c.pkg(cols[1], r1, W, H, "engine", ["prober, loop, classifier,", "path, discovery"])
    ntf = c.pkg(cols[2], r1, W, H, "notify", ["Notifier, policy,", "scheduler, delivery"])
    srv = c.pkg(cols[3], r1, W, H, "services", ["host service checks", "(optional component)"])
    spd = c.pkg(cols[4], r1, W, H, "speedtest", ["scheduled speed test", "(optional component)"])
    stg = c.pkg(cols[5], r1, W, H, "settings", ["manager, hub, registry,", "validation, transfer"])
    cli_ = c.pkg(cols[0], r2, W, H, "clients", ["seen devices, names", "(optional component)"])
    liv = c.pkg(cols[1], r2, W, H, "live", ["LiveStreamMessage,", "/ws broadcaster"])
    inc = c.pkg(cols[2], r2, W, H, "incidents", ["Incident, outages,", "evidence, inspector"])
    rep = c.pkg(cols[4], r2, W, H, "reports", ["reliability, dossier,", "AI pack, redaction"])
    acc = c.pkg(cols[5], r2, W, H, "access", ["sign-in password,", "read token"])
    fy = 546
    db = c.pkg(cols[0], fy, W, H, "db", ["repository, migrations,", "rollups, retention"])
    mod = c.pkg(cols[1], fy, W, H, "models", ["ProbeSample,", "TargetStats, TargetConfig"])
    cap = c.pkg(cols[2], fy, W, H, "capabilities", ["Capability, PollResult,", "Driver protocol"])
    drv = c.pkg(cols[3], fy, W, H, "drivers", ["ASUS, OpenWrt, SNMP,", "UPnP IGD, Xfinity XB"])
    lin = c.pkg(cols[4], fy, W, H, "lines", ["access-line types", "(DOCSIS) and wording"])
    obs = c.pkg(cols[5], fy, W, H, "observability", ["logs, telemetry,", "gauges, /metrics"])
    # entry and interface
    c.edge([cli.left(0.5), main.right(0.5)], "depend")
    c.edge([main.bottom(0.8), (main.x + main.w * 0.8, 190), (api.cx, 190), api.top(0.5)], "depend")
    c.edge([main.bottom(0.3), (main.x + main.w * 0.3, 190), (web.cx - 30, 190), (web.cx - 30, web.y)], "depend")
    c.edge([api.left(0.5), web.right(0.5)], "depend")
    c.edge([api.right(0.5), mcp.left(0.5)], "depend")
    # into the feature band (the arrow ends on the band's border: it reaches the band, not one package)
    c.edge([(main.x + 18, main.y + main.h), (main.x + 18, 300)], "depend")
    c.text(main.x + 28, 232, "COMPONENTS in main.py:", size=11, halo=True)
    c.text(main.x + 28, 247, "9 of the 11 feature packages", size=11, halo=True)
    c.edge([api.bottom(0.5), (api.cx, 300)], "depend", "11 of 11", at=(api.cx + 8, 290), anchor="start", dy=0)
    c.edge([mcp.bottom(0.5), (mcp.cx, 300)], "depend", "6 of 11", at=(mcp.cx + 8, 290), anchor="start", dy=0)
    # inside the feature band
    c.edge([eng.right(0.5), ntf.left(0.5)], "depend")
    c.edge([srv.left(0.5), ntf.right(0.5)], "depend")
    c.edge([spd.top(0.5), (spd.cx, 318), (ntf.cx + 30, 318), (ntf.cx + 30, ntf.y)], "depend")
    c.edge([eng.bottom(0.8), liv.top(0.8)], "depend")
    c.edge([liv.top(0.45), (liv.x + liv.w * 0.45, 403), (dev.cx, 403), dev.bottom(0.5)], "depend")
    c.edge([ntf.bottom(0.5), inc.top(0.5)], "depend")
    c.edge([rep.left(0.5), inc.right(0.5)], "depend")
    c.edge([stg.bottom(0.5), acc.top(0.5)], "depend")
    # to the foundation
    c.edge([(620, 500), (620, 520)], "depend", "imported by every feature package, and by api, mcp, web and the app root", at=(632, 514),
           anchor="start", dy=0)
    c.edge([db.right(0.5), mod.left(0.5)], "depend")
    c.edge([drv.left(0.5), cap.right(0.5)], "depend")
    c.edge([lin.left(0.5), drv.right(0.5)], "depend")
    c.note(24, 632, [
        "Not a strict layering. Examples that point up: db imports settings and incidents; observability (the gauges) imports devices, live,",
        "settings and speedtest; settings (the appliers, the registry) imports engine, notify, services and web; engine imports live, notify, settings and",
        "speedtest. config.py imports the settings models of 15 packages. Only main.py imports the api package (tests/test_module_layout.py).",
        "Band arrows count the packages reached: api imports all 11 feature packages, COMPONENTS in main.py 9 (not access, reports),",
        "mcp 6 (devices, engine, incidents, reports, services, speedtest). Small root modules (paths, secrets, timeofday, grades,",
        "time_windows, system_service, probe_interval, yamlsafe, security) are helpers used by several packages and are not drawn.",
    ], w=1192)
    return c


@diagram
def d02_classes_state():
    c = Canvas("02-classes-state", 1300, 780, "The component contract and AppState",
               "Class diagram: Context, Component, LivePart and run_components build AppState, the composition root.")
    c.title_bar("Composition root: Context, Component, LivePart, AppState",
                "components.py and state.py. AppState holds every part the app is made of; each component fills its own")
    ctx = c.cls(46, 80, "Context", [
        "app: FastAPI", "config: AppConfig", "state: AppState", "settings: SettingsHub | None",
        "notifier: Notifier | None", "line_load: LineLoad | None", "components: List[Component]", "tasks: List[Task]"],
        ["spawn(coro) -> Task", "live_parts() -> Tuple[LivePart, ...]"], min_w=300)
    comp = c.cls(46, ctx.y + ctx.h + 70, "Component", [
        "name: str", "start: Callable | None", "stop: Callable | None", "live_part: LivePart | None"], [], w=ctx.w)
    live = c.cls(46, comp.y + comp.h + 60, "LivePart", ["name: str", "value: Callable[[SystemDiagnosis], Any]"],
                 [], stereo="«frozen dataclass»", w=ctx.w)
    run = c.cls(46, live.y + live.h + 40, "components.run_components", [],
                ["register each module in order", "install AppState, start in order", "at exit: cancel tasks, stop in reverse"],
                kind="external", stereo="«async context manager»", w=ctx.w)
    st = c.cls(470, 80, "AppState", [
        "config: AppConfig", "repository: DatabaseRepository", "prober: NetworkProber", "path: PathManager",
        "classifier: OutageClassifier", "devices: DeviceRegistry", "device_supervisor: DeviceSupervisor",
        "service_checker: ServiceChecker", "notifier: Notifier", "secret_store: SecretStore",
        "credentials: CredentialSources", "settings: SettingsManager", "access: AccessManager",
        "speedtest: SpeedTestRunner", "preview: PreviewJobs", "discovery: DiscoveryJobs", "drift: DriftChecker",
        "seen_devices: SeenDevices", "answers: AnswerCache", "client_names: ClientNames"],
        [], stereo="«dataclass»")
    c.edge([(ctx.x + ctx.w, 151), (st.x, 151)], "assoc", "state", at=((ctx.x + ctx.w + st.x) / 2, 151), dy=-6)
    c.edge([ctx.bottom(0.5), comp.top(0.5)], "aggregate", "components  0..*", at=(ctx.cx + 8, ctx.y + ctx.h + 38), anchor="start", dy=0)
    c.edge([comp.bottom(0.5), live.top(0.5)], "compose", "live_part  0..1", at=(comp.cx + 8, comp.y + comp.h + 33), anchor="start", dy=0)
    c.edge([run.left(0.5), (22, run.cy), (22, ctx.cy), ctx.left(0.5)], "depend")
    c.text(16, (run.cy + ctx.cy) / 2 + 20, "creates a Context, registers, starts, stops", size=11, anchor="middle", rotate=-90, halo=True)
    c.note(470, st.y + st.h + 22, [
        "pengumon.state.get_state(connection) -> AppState is the FastAPI dependency (StateDep in api/common.py).",
        "It returns an empty AppState before the lifespan has built one, so a part that is None answers 503.",
    ])
    tbl = c.pkg(850, 80, 420, 300, "who fills what (register(ctx))", [], dash=None, size=12)
    rows = [
        ("lifespan (main.py)", "config, repository (built, not opened)"),
        ("storage", "opens the repository; live part incidents_version"),
        ("settings", "settings, secret_store, access, ctx.settings (hub)"),
        ("", "live part settings_revision"),
        ("devices", "devices, device_supervisor, credentials, live part"),
        ("probing", "prober, path (starts the probe loop)"),
        ("line_load", "ctx.line_load; live part line"),
        ("notify", "notifier (and ctx.notifier)"),
        ("classifier", "classifier"),
        ("speedtest", "speedtest"),
        ("settings_preview", "preview"),
        ("services", "service_checker"),
        ("clients", "seen_devices"),
        ("discovery", "discovery, drift"),
    ]
    y = 118
    for a, b in rows:
        if a:
            c.text(862, y, a, size=11, bold=True, mono=False)
        c.text(972, y, b, size=11, fill=MUTED)
        y += 17
    c.text(862, y + 6, "retention, incident_evidence and runtime fill no part.", size=11, fill=MUTED)
    return c


@diagram
def d03_classes_round():
    c = Canvas("03-classes-round", 1380, 850, "Classes of the probe round",
               "Class diagram: the probe loop, the prober, the classifier with its core and tracker, the live message and the broadcaster.")
    c.title_bar("Classes of one probe round", "engine/loop.py, engine/prober.py, engine/classifier/, models/probes.py, live/")
    X = [30, 380, 730, 1080]
    loop = c.cls(X[0], 100, "engine.loop", [], [
        "probe_background_worker(...)", "check_live_parts(parts)", "dns_due(round_index, cfg)"],
        kind="external", stereo="«module»", w=300)
    cm = c.cls(X[0], 240, "ConnectionManager", ["active_connections: List[WebSocket]"],
               ["publish(message)", "run_broadcaster()", "broadcast(message)", "request_full(ws)"], stereo="«ws_manager, live/ws.py»", w=300)
    msg = c.cls(X[0], 420, "LiveStreamMessage", [
        "timestamp: float", "diagnosis: SystemDiagnosis", "targets: List[TargetStats]", "devices: Dict[str, dict]",
        "line: dict | None", "incidents_version: int", "settings_revision: int | None"], [], stereo="«pydantic, live/message.py»", w=300)
    diag = c.cls(X[0], msg.y + msg.h + 40, "SystemDiagnosis", ["status: StatusCode", "cause_code: CauseCode", "title: str",
                                                               "active_incident: Incident | None", "load_pct: float | None"], [],
                 stereo="«pydantic»", w=300)
    prober = c.cls(X[1], 100, "NetworkProber", [
        "stats: Dict[str, TargetStats]", "last_samples: Dict[str, ProbeSample]", "window: int", "ping_timeout: float"],
        ["execute_probe_round(targets, dns_probes)", "probe_target(target) -> ProbeSample", "probe_icmp(target)",
         "probe_socket(target)", "probe_dns(dns_cfg)", "probing_problem() -> (why, fix) | None"], w=300)
    stats = c.cls(X[1], 420, "TargetStats", [
        "target_id: str", "category: CategoryType", "sent: int", "received: int", "loss_recent_pct: float", "last_ms: float | None",
        "recent_latencies: List[float | None]", "status: up | degraded | down"], [], stereo="«pydantic»", w=300)
    sample = c.cls(X[1], stats.y + stats.h + 40, "ProbeSample", [
        "target_id: str", "timestamp: float", "success: bool", "latency_ms: float | None", "packet_loss_pct: float"], [],
        stereo="«pydantic»", w=300)
    cl = c.cls(X[2], 100, "OutageClassifier", [
        "core: ClassifierCore", "repository: DatabaseRepository | None", "load: LineLoad | None",
        "last_diagnosis: SystemDiagnosis", "speedtest_active: Callable | None", "on_incident_started: Callable | None",
        "on_incident_resolved: Callable | None", "on_incident_escalated: Callable | None"],
        ["evaluate(samples, stats) -> SystemDiagnosis", "not_probing(reason, fix)", "cancel_background()"], w=312)
    core = c.cls(X[2], 420, "ClassifierCore", ["config: ClassifierConfig", "line: LineWording", "tracker: IncidentTracker",
                                                 "last_upstream_issue_ts: float"], ["step(m, ts, reading, testing) -> StepResult"], w=312)
    trk = c.cls(X[2], core.y + core.h + 40, "IncidentTracker", [
        "active_incident: Incident | None", "pending: Incident | None", "failure_counter: int", "recovery_counter: int"],
        ["observe(verdict, ...) -> TrackerOutcome", "flush_pending() -> LatencySpike | None", "stop_measuring(ts)"], w=300)
    repo = c.cls(X[3], 100, "DatabaseRepository", [], [], kind="external", stereo="«04-classes-repository»", w=250)
    load = c.cls(X[3], 210, "LineLoad", [], [], kind="external", stereo="«engine/load.py»", w=250)
    ntf = c.cls(X[3], 320, "Notifier", [], [], kind="external", stereo="«06-classes-alerts»", w=250)
    inc = c.cls(X[3], trk.y + 10, "Incident", ["id: int | None", "start_time: float", "cause_code: CauseCode", "severity: SeverityType",
                                               "resolved: bool", "load_pct: float | None"], [], stereo="«pydantic»", w=250)
    # the loop
    c.edge([loop.right(0.4), (X[1], loop.y + loop.h * 0.4)], "depend", "calls", at=(loop.x + loop.w + 25, loop.y + loop.h * 0.4), dy=-6)
    c.edge([loop.top(0.4), (loop.x + loop.w * 0.4, 84), (cl.cx, 84), cl.top(0.5)], "depend", "evaluate()", at=(cl.cx - 160, 84), dy=-5)
    c.edge([loop.top(0.7), (loop.x + loop.w * 0.7, 62), (repo.cx, 62), repo.top(0.5)], "depend", "insert_samples()", at=(repo.cx - 150, 62), dy=-5)
    c.edge([loop.bottom(0.5), cm.top(0.5)], "depend", "ws.publish()", at=(loop.cx + 8, (loop.y + loop.h + cm.y) / 2 + 3), anchor="start", dy=0)
    c.edge([cm.bottom(0.5), msg.top(0.5)], "aggregate", "_pending  0..1", at=(cm.cx + 8, (cm.y + cm.h + msg.y) / 2 + 3), anchor="start", dy=0)
    c.edge([msg.bottom(0.5), diag.top(0.5)], "aggregate", "diagnosis", at=(msg.cx + 8, (msg.y + msg.h + diag.y) / 2 + 3), anchor="start", dy=0)
    c.edge([msg.right(0.35), (stats.x, msg.y + msg.h * 0.35)], "aggregate", "targets 0..*", at=((msg.x + msg.w + stats.x) / 2 + 6, msg.y + msg.h * 0.35), dy=-9)
    # prober
    c.edge([prober.bottom(0.5), (prober.cx, stats.y)], "compose", "stats  0..*", at=(prober.cx + 8, (prober.y + prober.h + stats.y) / 2 + 3), anchor="start", dy=0)
    c.edge([prober.right(0.85), (X[1] + 300 + 14, prober.y + prober.h * 0.85), (X[1] + 300 + 14, sample.cy), sample.right(0.5)], "depend", "creates",
           at=(X[1] + 300 + 20, sample.cy - 60), anchor="start", dy=0)
    # classifier
    c.edge([cl.bottom(0.5), (cl.cx, core.y)], "compose", "core", at=(cl.cx + 8, (cl.y + cl.h + core.y) / 2 + 3), anchor="start", dy=0)
    c.edge([core.bottom(0.5), trk.top(0.5)], "compose", "tracker", at=(core.cx + 8, (core.y + core.h + trk.y) / 2 + 3), anchor="start", dy=0)
    c.edge([(cl.x + cl.w, repo.cy), repo.left(0.5)], "assoc", "repository", at=((cl.x + cl.w + repo.x) / 2, repo.cy), dy=-6)
    c.edge([(cl.x + cl.w, load.cy), load.left(0.5)], "assoc", "load", at=((cl.x + cl.w + load.x) / 2, load.cy), dy=-6)
    c.edge([(cl.x + cl.w, ntf.cy), ntf.left(0.5)], "depend", "callbacks", at=((cl.x + cl.w + ntf.x) / 2, ntf.cy), dy=-6)
    c.edge([(trk.x + trk.w, inc.y + 40), (inc.x, inc.y + 40)], "assoc", "0..1", at=((trk.x + trk.w + inc.x) / 2, inc.y + 40), dy=-6)
    c.note(730, 785, ["ClassifierCore.step is also what the outage-rules replay runs", "(engine/replay.py), so a preview gives the live verdicts."], w=600)
    c.note(380, 785, ["Round: NetworkProber -> insert_samples ->", "OutageClassifier.evaluate -> ws.publish (see 07)."], w=330)
    return c


@diagram
def d04_classes_repository():
    c = Canvas("04-classes-repository", 1360, 880, "The repository layer",
               "Class diagram: DatabaseRepository inherits one query mixin per domain and RepositoryCore, which owns the connections.")
    c.title_bar("Storage: DatabaseRepository and its query mixins", "db/repository.py holds no SQL; each mixin owns the queries of one domain (db/*.py)")
    stor = c.cls(30, 90, "db.storage", [], ["repository_for(config) -> DatabaseRepository", "check_database(db_path)",
                                            "register(ctx): repository.initialize()"], kind="external", stereo="«module, the first component»", w=330)
    repo = c.cls(420, 90, "DatabaseRepository", [], [], stereo="«db/repository.py»", w=290)
    core = c.cls(740, 90, "RepositoryCore", [
        "db_path: str", "retention_days, rollup_retention_days, ...", "sample_flush_seconds: float", "probe_interval_seconds: float",
        "hidden_targets: Set[str]", "_db: Database", "_sample_buffer: List[ProbeSample]", "_incidents_version: int",
        "_incidents_cache: Dict"],
        ["initialize()", "close()", "read()", "get_meta(key) / set_meta(key, value)", "cleanup_old_samples(**overrides)",
         "incidents_version, path_changes"], w=336)
    dbc = c.cls(1110, 90, "Database", ["readers: int (READERS = 3)"], ["write(): the one writer", "read(): read-only, pooled", "open() / close()"],
                kind="external", stereo="«homeguard, vendored»", w=230)
    c.edge([stor.right(0.4), (repo.x, stor.y + stor.h * 0.4)], "depend", "creates", at=((stor.x + stor.w + repo.x) / 2, stor.y + stor.h * 0.4), dy=-6)
    core_y = core.y + 30
    c.edge([repo.right(0.5), (core.x, repo.cy)], "inherit")
    c.edge([core.right(0.3), (dbc.x, core.y + core.h * 0.3)], "compose", "_db", at=((core.x + core.w + dbc.x) / 2 + 4, core.y + core.h * 0.3), dy=-12)
    mixins = [
        ("ProbeQueries", "db/probes.py", ["insert_samples()", "flush_samples()", "get_history_answer()"], "samples, rollup_10s/1m/15m"),
        ("IncidentQueries", "db/incidents.py", ["create_incident()", "resolve_incident()", "get_recent_incidents()"], "incidents"),
        ("DeviceQueries", "db/devices.py", ["buffer_device_sample()", "insert_line_sample()", "get_device_samples()"], "device_samples, line_samples"),
        ("ClientQueries", "db/clients.py", ["put_seen_devices()", "set_client_name()", "insert_mesh_counts()"], "seen_devices, client_names, mesh_samples"),
        ("SettingsQueries", "db/settings.py", ["load_settings()", "save_settings()", "settings_conflicts()"], "settings_values/items/versions"),
        ("PathQueries", "db/path.py", ["load_path()", "save_path()", "path_events()"], "path_targets/versions/events"),
        ("TrafficQueries", "db/traffic.py", ["upsert_traffic_hours()", "insert_device_event()", "get_traffic_hours()"], "traffic_hourly, traffic_apps, device_events"),
        ("EvidenceQueries", "db/evidence.py", ["write_incident_evidence()", "get_incident_evidence()", "prune_incident_evidence()"], "incident_evidence*"),
        ("SpeedTestQueries", "db/speedtests.py", ["insert_speed_test()", "get_speed_tests()", "latest_speed_test()"], "speed_tests"),
        ("SpikeQueries", "db/spikes.py", ["create_latency_spike()", "latency_spikes_between()"], "latency_spikes"),
        ("TargetQueries", "db/targets.py", ["list_custom_targets()"], "custom_targets (legacy)"),
    ]
    bus_y = 410
    px = 218
    boxes = []
    for i, (name, f, ms, tables) in enumerate(mixins):
        row = 0 if i < 6 else 1
        col = i if row == 0 else i - 6
        x = 30 + px * col + (px / 2 if row else 0)
        y = 450 if row == 0 else 600
        b = c.cls(x, y, name, [f], ms, w=204)
        c.text(x + 8, b.y + b.h + 14, tables, size=10, fill=MUTED)
        boxes.append((b, row))
    # the bus: from DatabaseRepository down, then to each mixin (row 1 through the gaps of row 0)
    c.line(repo.cx, repo.y + repo.h, repo.cx, bus_y, sw=1.3)
    xs = [bx.cx for bx, _ in boxes]
    c.line(min(xs), bus_y, max(xs), bus_y, sw=1.3)
    for b, row in boxes:
        if row == 0:
            c.edge([(b.cx, bus_y), (b.cx, b.y)], "inherit")
        else:
            c.edge([(b.cx, bus_y), (b.cx, b.y)], "inherit")
    c.text(repo.cx + 10, bus_y - 8, "inherits 11 mixins and RepositoryCore", size=11, halo=True)
    mig = c.cls(30, 790, "db.migrations", [], ["migrate(db_path) -> schema version", "v001 ... v026: VERSION + async migrate(db)"],
                kind="external", stereo="«package; run by RepositoryCore.initialize() and storage.check_database()»", w=520)
    return c


@diagram
def d05_classes_devices():
    c = Canvas("05-classes-devices", 1400, 1130, "Devices, drivers, monitors and capabilities",
               "Class diagram: Device polls a Driver and hands the PollResult to a Monitor; the registry, the supervisor and the capability types.")
    c.title_bar("Devices: Device, Driver, Monitor and the capability readings",
                "devices/device.py, devices/monitors.py, devices/registry.py, devices/component.py, capabilities/__init__.py, drivers/")
    sup = c.cls(30, 90, "DeviceSupervisor", [
        "registry: DeviceRegistry", "_tasks: Dict[str, Task]", "_config  (the live config)"],
        ["build_all(configs)", "apply(configs) -> ApplyResult", "start()", "stop()"], w=330)
    reg = c.cls(30, 300, "DeviceRegistry", [
        "_devices: Tuple[Device, ...]", "errors: Dict[str, str]", "speed_test_running: Callable"],
        ["get(device_id) -> Device | None", "all()", "providing(capability)", "offering(capability)", "primary(capability)",
         "line_technology()", "replace(devices)", "aclose()"], w=330)
    dev = c.cls(430, 300, "Device", [
        "id: str", "driver: Driver", "monitor: Monitor", "interval_seconds: float", "min_interval_seconds: float", "enabled: bool",
        "config: DeviceConfig | None"],
        ["run()", "poll(force) -> snapshot", "read_wan_counters() -> WanReading | None", "latest_snapshot", "set_credentials(user, password)",
         "aclose()"], w=330)
    pr = c.cls(430, 90, "PollResult", ["readings: Mapping[Capability, Reading]", "missing: Mapping[Capability, str]", "gaps: Mapping[str, Gap]"], [],
               stereo="«frozen dataclass»", w=330)
    cap = c.cls(830, 90, "Capability", ["WAN_COUNTERS", "ACCESS_LINE", "ROUTER_SYSTEM", "CLIENT_INVENTORY", "MESH", "TRAFFIC_USAGE"], [],
                kind="enum", stereo="«enumeration»", w=230)
    cr = c.cls(1130, 90, "ClientsReading", ["clients: Tuple[Client, ...]", "online_known: bool"], [], stereo="«frozen dataclass»", w=250)
    cl = c.cls(1130, 220, "Client", ["key: str", "label_parts: Tuple[str, ...]", "ip, mac: str | None", "connection: wired | wifi", "band: str | None",
                                     "node: str | None", "online: bool"], [], stereo="«frozen dataclass»", w=250)
    drv = c.cls(830, 300, "Driver", ["name: ClassVar[str]", "offers: ClassVar[FrozenSet]", "options_model: ClassVar[type]",
                                       "default_poll_seconds: ClassVar[float]"],
                ["from_config(cfg, credentials) -> Driver", "missing_configuration() -> str | None", "set_credentials(user, password)",
                 "poll() -> PollResult", "aclose()"], kind="protocol", stereo="«protocol»", w=280)
    mon = c.cls(430, 590, "Monitor", ["latest_snapshot: object"], ["on_unconfigured(disabled)", "on_error(ts, error: DriverError)",
                                                                   "on_result(ts, result: PollResult)"], kind="protocol", stereo="«protocol»", w=330)
    # drivers: name, offers (Capability values)
    spec = [("AsusWrtDriver", ["wan_counters", "router_system", "client_inventory", "mesh", "traffic_usage"]),
            ("OpenWrtDriver", ["wan_counters", "router_system", "client_inventory"]),
            ("SnmpDriver", ["wan_counters", "router_system"]),
            ("UpnpIgdDriver", ["wan_counters"]),
            ("XfinityXbDriver", ["access_line"])]
    xs = [830, 1015, 1200]
    bus_y = 560
    boxes = []
    for i, (n, offers) in enumerate(spec):
        row = 0 if i < 3 else 1
        col = i if row == 0 else i - 3
        x = xs[col] + (92 if row else 0)
        y = 590 if row == 0 else 800
        b = c.cls(x, y, n, ["name = " + repr({"AsusWrtDriver": "asuswrt", "OpenWrtDriver": "openwrt", "SnmpDriver": "snmp", "UpnpIgdDriver": "upnp_igd", "XfinityXbDriver": "xfinity_xb"}[n]).replace("'", '"'),
                            "offers:"] + ["  " + o for o in offers], [], w=170)
        boxes.append((b, row))
    c.line(drv.cx, drv.y + drv.h, drv.cx, bus_y, sw=1.3)
    xs_ = [b.cx for b, _ in boxes]
    c.line(min(xs_), bus_y, max(xs_), bus_y, sw=1.3)
    for b, row in boxes:
        c.edge([(b.cx, bus_y), (b.cx, b.y)], "realize")
    c.text(drv.cx + 10, bus_y - 8, "5 drivers implement it (no base class: a typing.Protocol)", size=11, halo=True)
    lm = c.cls(30, 790, "LineMonitor", ["latest_snapshot: DocsisSignalSnapshot", "device_id: str"],
               ["watch_levels(config)", "watch_probes(probe_loss)", "on_result(ts, result)"], w=290)
    rm = c.cls(370, 790, "RouterMonitor", ["latest_snapshot: RouterMetricsSnapshot", "latest_clients: ClientsReading | None",
                                            "latest_mesh: MeshReading | None", "wan: WanRates"],
               ["watch_clients(sink)", "watch_load(line_load, busy_load_pct)", "watch_levels(config)", "on_result(ts, result)"], w=330)
    # relations
    c.edge([sup.bottom(0.5), reg.top(0.5)], "assoc", "registry", at=(sup.cx + 8, (sup.y + sup.h + reg.y) / 2 + 3), anchor="start", dy=0)
    c.edge([reg.right(0.35), (dev.x, reg.y + reg.h * 0.35)], "compose", "0..*", at=((reg.x + reg.w + dev.x) / 2, reg.y + reg.h * 0.35), dy=-8)
    c.edge([(dev.x + dev.w, dev.y + 38), (drv.x, dev.y + 38)], "compose", "driver", at=((dev.x + dev.w + drv.x) / 2, dev.y + 38), dy=-8)
    c.edge([dev.bottom(0.5), mon.top(0.5)], "assoc", "monitor", at=(dev.cx + 8, (dev.y + dev.h + mon.y) / 2 + 3), anchor="start", dy=0)
    c.edge([lm.top(0.5), (lm.cx, 735), (mon.cx - 40, 735), (mon.cx - 40, mon.y + mon.h)], "realize")
    c.edge([rm.top(0.5), (rm.cx, 735), (mon.cx + 40, 735), (mon.cx + 40, mon.y + mon.h)], "realize")
    c.edge([pr.right(0.3), cap.left(0.3)], "assoc", "keys", at=((pr.x + pr.w + cap.x) / 2, pr.y + pr.h * 0.3), dy=-6)
    c.edge([cr.bottom(0.5), cl.top(0.5)], "compose", "0..*", at=(cr.cx + 8, (cr.y + cr.h + cl.y) / 2 + 3), anchor="start", dy=0)
    c.edge([drv.top(0.2), (drv.x + drv.w * 0.2, 270), (pr.cx + 80, 270), (pr.cx + 80, pr.y + pr.h)], "depend", "poll() returns", at=(drv.x + 20, 266), anchor="start", dy=0)
    c.note(30, 520, ["Reading is one of WanCounters, SystemReading,", "LineReading, ClientsReading, MeshReading, TrafficReading",
                     "(capabilities/__init__.py: Reading = object)."], w=370)
    c.note(470, 1010, ["devices/registry.py build_device(cfg, ...) picks the monitor:",
                     "monitor_class() gives LineMonitor for ACCESS_LINE,",
                     "RouterMonitor for WAN_COUNTERS / ROUTER_SYSTEM,",
                     "and refuses a driver that offers both."], w=400)
    c.note(30, 1010, ["DeviceSupervisor builds the devices of the config and", "keeps one polling task (Device.run) per id; a saved", "device list is applied live (apply)."], w=400)
    return c


@diagram
def d06_classes_alerts():
    c = Canvas("06-classes-alerts", 1400, 960, "The notifier, its policy and scheduler",
               "Class diagram: Notifier decides which incident or outage alerts, AlertPolicy says when, AlertScheduler holds the timers, "
               "and the channels deliver.")
    c.title_bar("Alerts: Notifier, AlertPolicy, AlertScheduler and the channels",
                "notify/notifier.py, policy.py, scheduler.py, outbox.py, messages.py, delivery.py, webhook.py, channels.py")
    pol = c.cls(30, 90, "AlertPolicy", [
        "min_severity: str", "delay_seconds: float", "repeat_window_seconds: float", "quiet: QuietHours", "new_devices: NewDeviceAlerts",
        "outage_rules: Rules"],
        ["passes_severity(severity) -> bool", "exempt(severity) -> bool", "incident_time(start_time, severity) -> Timing",
         "quiet_time(at, severity) -> Timing", "repeat_allowed(last_sent, now) -> bool"], w=330)
    tim = c.cls(30, 360, "Timing", ["at: float", "held: bool", "moved_from: float | None"], [], stereo="«frozen dataclass»", w=330)
    nt = c.cls(430, 90, "Notifier", [
        "url, token  (ntfy)", "webhooks: List[WebhookSender]", "policy: AlertPolicy", "_timers: AlertScheduler",
        "_outbox: Outbox  (outbox.py)", "_started: Dict[(channel, cause), float]", "_handed: Dict[int, str]", "_current: _Live | None", "_member: Dict[int, _Live]"],
        ["build(settings, store, ...) -> Notifier", "reconfigure(ntfy_url, ntfy_token, senders, public_url, rules)",
         "on_incident_started(incident)", "on_incident_escalated(incident)", "on_incident_resolved(incident)",
         "notify_service_down(...) / notify_service_up(...)", "notify_path_changed(changes)", "notify_speed_slow(...) / notify_certificate(...)",
         "schedule_devices_new(queue) / cancel_devices_new()", "send_test()", "aclose()"], w=440)
    sch = c.cls(930, 90, "AlertScheduler", ["_pending: Dict[str, _Pending]"],
                ["schedule(key, due, emit)", "reschedule(key) / reschedule_all()", "drop(key)", "cancel_all()"], w=430)
    pen = c.cls(930, sch.y + sch.h + 40, "_Pending", ["due: Callable[[], Timing | None]", "emit: Callable[[Timing], None]", "handle"], ["cancel()"], w=430)
    live = c.cls(930, pen.y + pen.h + 40, "_Live", ["outage: OutageBuilder", "first: Incident", "severity: str", "dropped: bool", "suppressed: bool"], [],
                 stereo="«one outage being followed»", w=430)
    ob = c.cls(930, live.y + live.h + 36, "OutageBuilder", [], [], kind="external", stereo="«incidents/outages.py»", w=430)
    chn = c.cls(30, 520, "Channels", ["url: str | None", "token: str | None", "senders: List[WebhookSender]"], [],
                stereo="«build_channels(settings, ...)»", w=330)
    msgs = c.cls(430, 520, "messages", [], ["incident_started(policy, incident, timing) -> Alert", "outage_started(policy, first, ...) -> Alert",
                                            "incident_resolved(policy, incident) -> Alert", "devices_new(policy, sightings, ...) -> Alert"],
                 kind="external", stereo="«module»", w=440)
    alert = c.cls(430, msgs.y + msgs.h + 70, "Alert", ["event: str", "severity: str", "title: str", "message: str", "priority, tags",
                                                         "incident_id, cause, outage_id, drops", "devices: List[dict] | None"], [],
                  stereo="«dataclass»", w=440)
    wh = c.cls(930, 760, "WebhookSender", ["config: WebhookConfig", "format: json | slack | discord"],
               ["payload(alert) -> dict", "send(client, alert) -> reason | None   # one retry"], w=430)
    dl = c.cls(30, 730, "delivery", [], ["deliver(channel, alert, send)   # span, count, timing", "send_ntfy(client, url, token, ...)",
                                          "make_test_alert(now)"], kind="external", stereo="«module»", w=376)
    c.edge([(nt.x, pol.y + 60), (pol.x + pol.w, pol.y + 60)], "assoc", "policy", at=((nt.x + pol.x + pol.w) / 2, pol.y + 60), dy=-6)
    c.edge([pol.bottom(0.5), tim.top(0.5)], "depend", "returns", at=(pol.cx + 8, (pol.y + pol.h + tim.y) / 2 + 3), anchor="start", dy=0)
    c.edge([nt.right(0.1), (sch.x, nt.y + nt.h * 0.1)], "compose", "_timers", at=((nt.x + nt.w + sch.x) / 2, nt.y + nt.h * 0.1), dy=-8)
    c.edge([sch.bottom(0.5), pen.top(0.5)], "compose", "0..*", at=(sch.cx + 8, (sch.y + sch.h + pen.y) / 2 + 3), anchor="start", dy=0)
    c.edge([(nt.x + nt.w, 330), (905, 330), (905, live.y + 40), (live.x, live.y + 40)], "compose")
    c.text(900, live.y - 6, "_current, _member 0..*", size=11, halo=True, anchor="end")
    c.edge([live.bottom(0.5), ob.top(0.5)], "aggregate", "outage", at=(live.cx + 8, (live.y + live.h + ob.y) / 2 + 3), anchor="start", dy=0)
    c.edge([nt.bottom(0.4), msgs.top(0.4)], "depend", "builds the text", at=(nt.x + nt.w * 0.4 + 8, (nt.y + nt.h + msgs.y) / 2 + 3), anchor="start", dy=0)
    c.edge([msgs.bottom(0.5), alert.top(0.5)], "depend", "returns", at=(msgs.cx + 8, (msgs.y + msgs.h + alert.y) / 2 + 3), anchor="start", dy=0)
    c.edge([(nt.x + nt.w, 425), (885, 425), (885, 690), (wh.cx, 690), wh.top(0.5)], "aggregate", "webhooks  0..*", at=(895, 684), anchor="start", dy=-6)
    c.edge([(wh.x, alert.cy + 30), (alert.x + alert.w, alert.cy + 30)], "depend", "payload(alert)", at=((wh.x + alert.x + alert.w) / 2, alert.cy + 30), dy=-6)
    c.edge([(nt.x, nt.y + nt.h - 20), (410, nt.y + nt.h - 20), (410, 670), (dl.cx, 670), (dl.cx, dl.y)], "depend", "deliver()", at=(dl.cx + 8, 664), anchor="start", dy=-4)
    c.edge([(nt.x, nt.y + nt.h - 50), (395, nt.y + nt.h - 50), (395, 480), (chn.x + chn.w * 0.8, 480), (chn.x + chn.w * 0.8, chn.y)], "depend",
           "build, reconfigure", at=(chn.x + chn.w * 0.8 + 8, 474), anchor="start", dy=-4)
    c.note(30, 880, ["Quiet hours and the repeat window live in AlertPolicy (pure: no clock, told the time);",
                     "AlertScheduler calls due() again when its timer fires and when the rules change; the Outbox runs each channel in its own task and keeps what it could not send."], w=1330)
    return c


@diagram
def d07_classes_settings():
    c = Canvas("07-classes-settings", 1400, 940, "The settings hub and registry",
               "Class diagram: SettingsManager validates and stores a settings document, then publishes a Change on the SettingsHub to the appliers; "
               "the registry describes every key.")
    c.title_bar("Settings: SettingsManager, SettingsHub, SettingsDocument and the registry",
                "settings/manager.py, hub.py, document.py, validate.py, registry.py")
    mgr = c.cls(30, 90, "SettingsManager", [
        "config: AppConfig            # the live config", "repository: DatabaseRepository", "secrets: SecretStore", "hub: SettingsHub",
        "revision: int", "_document: SettingsDocument", "_lock: asyncio.Lock"],
        ["load()   # one-time import, then the stored document", "validate(values, lists, secrets) -> Validation",
         "apply(base_revision, values, lists, secrets, source) -> Applied", "values() / list_items(name)", "secret_value(slot) / secret_states()",
         "versions() / version_draft(revision)", "export_yaml() / import_yaml(text)"], w=470)
    app = c.cls(46, 500, "Applied", ["revision: int", "summary: str", "applied: List[str]", "restart_needed: List[str]", "live_failed: List[str]"], [],
                stereo="«dataclass»", w=300)
    vc = c.cls(46, 670, "ValidationContext", ["config: AppConfig", "document: Callable", "env_overrides: Callable", "hop_ids: Callable",
                                                "secret_value: Callable", "slots: Callable"], [], stereo="«dataclass, validate.py»", w=300)
    hub = c.cls(600, 90, "SettingsHub", ["_subscriptions: List[Subscription]"],
                ["on(keys, prefixes, lists, slots, events, name)   # decorator", "publish(change) -> List[str]   # names that raised",
                 "subscribers(change) -> List[str]", "touched_by(name, change) -> List[str]"], w=430)
    sub = c.cls(600, 290, "Subscription", ["name: str", "apply: Callable[[Change], None | Awaitable]", "keys, prefixes, lists, slots, events"],
                ["touched(change) -> List[str]"], stereo="«frozen dataclass»", w=430)
    chg = c.cls(600, 450, "Change", ["keys: FrozenSet[str]", "lists: FrozenSet[str]", "slots: FrozenSet[str]", "events: FrozenSet[str]",
                                     "old: SettingsDocument | None", "new: SettingsDocument"], ["of(keys=, lists=, slots=, events=, old=, new=)", "empty -> bool"],
                stereo="«frozen dataclass»", w=430)
    doc = c.cls(600, 700, "SettingsDocument", ["values: Dict[str, Any]", "lists: Dict[str, List[dict] | None]"],
                ["value(key) / list_items(name)", "to_json() / from_json(data)"], stereo="«dataclass»", w=430)
    reg = c.pkg(1080, 90, 290, 370, "settings.registry", [], size=12)
    cx = 1090
    y = 136
    s1 = c.cls(1096, 124, "Setting", ["key: str   # dotted path", "section, group, label, effect", "unit, scale, rounds", "live: bool", "env: str | None"], [],
               stereo="«frozen dataclass»", w=260)
    s2 = c.cls(1096, s1.y + s1.h + 14, "ListSpec", ["name, path, section", "item_model: Type[BaseModel]"], [], stereo="«frozen dataclass»", w=260)
    s3 = c.cls(1096, s2.y + s2.h + 14, "SecretSlot", ["slot, label, kind, section", "env, pattern"], [], stereo="«frozen dataclass»", w=260)
        # re-draw package outline around them is not possible (already drawn): make the package tall enough in advance
    tbl = c.note(1080, 480, ["Module tables: SETTINGS (every key), BY_KEY,", "LISTS (the five lists), LIST_MAX, SECRET_SLOTS,", "SECTIONS (12, in page order)."], w=290, lh=15)
    ap = c.note(1080, 575, ["Appliers (subscribe on the hub at start), e.g.:", "probing.timeouts, probing.interval, notify.reconfigure,",
                            "devices (lists=['devices']), classifier.devices,", "clients.seen, services.checks, settings.retention,",
                            "settings.viewers, settings.logging."], w=290)
    # relations
    c.edge([mgr.right(0.15), (hub.x, mgr.y + mgr.h * 0.15)], "compose", "hub", at=((mgr.x + mgr.w + hub.x) / 2, mgr.y + mgr.h * 0.15), dy=-8)
    c.edge([hub.bottom(0.5), sub.top(0.5)], "compose", "0..*", at=(hub.cx + 8, (hub.y + hub.h + sub.y) / 2 + 3), anchor="start", dy=0)
    c.edge([sub.bottom(0.5), chg.top(0.5)], "depend", "apply(change)", at=(sub.cx + 8, (sub.y + sub.h + chg.y) / 2 + 3), anchor="start", dy=0)
    c.edge([chg.bottom(0.5), doc.top(0.5)], "aggregate", "old, new", at=(chg.cx + 8, (chg.y + chg.h + doc.y) / 2 + 3), anchor="start", dy=0)
    c.edge([(mgr.x + mgr.w * 0.8, mgr.y + mgr.h), (mgr.x + mgr.w * 0.8, 745), (doc.x, 745)], "aggregate", "_document", at=(mgr.x + mgr.w * 0.8 + 8, 739), anchor="start", dy=0)
    c.edge([(mgr.x + 60, mgr.y + mgr.h), (mgr.x + 60, app.y)], "depend", "returns", at=(mgr.x + 68, 430), anchor="start", dy=0)
    c.edge([(mgr.x, mgr.y + mgr.h - 20), (22, mgr.y + mgr.h - 20), (22, vc.cy), (vc.x, vc.cy)], "depend", "builds")
    c.edge([(mgr.x + mgr.w, mgr.y + mgr.h - 30), (570, mgr.y + mgr.h - 30), (570, chg.y + 60), (chg.x, chg.y + 60)], "depend", "builds, publishes", at=(564, chg.y + 54), anchor="end", dy=-4)
    c.note(30, 870, ["SettingsManager keeps the document and the environment; everything it must write goes through the repository (settings_* queries) and the SecretStore.",
                     "apply() writes secrets, commits the new revision, copies the document into the live AppConfig in one synchronous block, then publishes a Change."], w=1340)
    return c


@diagram
def d08_classes_seen():
    c = Canvas("08-classes-seen", 1320, 900, "The seen-devices tracker",
               "Class diagram: a router monitor hands each client list to SeenDevices, which learns a baseline, remembers devices in seen_devices "
               "and asks the Notifier to alert about new ones.")
    c.title_bar("New-device alerts: SeenDevices and what it works with",
                "clients/seen.py, clients/component.py, devices/monitors.py, db/clients.py, notify/notifier.py")
    rm = c.cls(30, 90, "RouterMonitor", ["_clients_sink: Callable | None", "latest_clients: ClientsReading | None", "latest_mesh: MeshReading | None"],
               ["watch_clients(sink)   # None stops it", "_tell_clients(ts, clients, mesh)"], w=330)
    cr = c.cls(30, 280, "ClientsReading", ["clients: Tuple[Client, ...]", "online_known: bool"], [], stereo="«capabilities, frozen dataclass»", w=330)
    sd = c.cls(450, 90, "SeenDevices", [
        "_repository: DatabaseRepository", "_notifier: Notifier | None", "_config: AppConfig", "_names: ClientNames",
        "_rows: Dict[str, SeenDevice]", "_queue: DeviceAlertQueue   # the waiting alerts", "_online: Dict[str, Set[str]]", "_baselines: Dict[str, dict]", "_dirty: Dict[str, SeenDevice]",
        "_lock: asyncio.Lock"],
        ["load(device_ids)", "observe(device_id, ts, reading, mesh)   # never raises", "mark_known(key, ts, client) -> SeenDevice", "forget(key)",
         "forget_sources(keep)", "baseline(device_id) / seen(key)", "alerts_sent(keys, at) / alerts_dropped(keys)", "alert_full() / given_names()",
         "aclose()"], w=470)
    row = c.cls(990, 90, "SeenDevice", ["key: str   # clients/keys.py client_key", "maker: str | None", "mac_suffix: str   # last 4 hex digits",
                                        "private: bool", "first_seen, last_seen: float", "state: 'new' | 'known'", "learned: bool",
                                        "known_at, alerted_at: float | None", "alert_pending: bool"], [], stereo="«dataclass, db/clients.py: one seen_devices row»", w=300)
    names = c.cls(990, 310, "ClientNames", ["_names: Dict[str, str]"], ["current() -> Dict[str, str]", "load(repository)", "set(repository, mac, name)"],
                  stereo="«clients/names.py»", w=300)
    sg = c.cls(990, 470, "Sighting", ["key: str", "client: Client   # MAC, IP: memory only", "node_label: str | None", "private: bool",
                                     "first_seen, seen_at: float", "returning: bool", "stored: bool"], [], stereo="«frozen dataclass»", w=300)
    ntf = c.cls(450, 560, "Notifier", [], ["schedule_devices_new(queue)", "cancel_devices_new()"], kind="external",
                stereo="«notify/notifier.py»", w=470)
    repo = c.cls(30, 560, "DatabaseRepository", [], ["get_seen_devices()", "put_seen_devices(rows, meta)", "delete_seen_devices(keys)"],
                 kind="external", stereo="«ClientQueries, db/clients.py»", w=330)
    c.edge([rm.right(0.45), (sd.x, rm.y + rm.h * 0.45)], "depend", "observe()", at=((rm.x + rm.w + sd.x) / 2, rm.y + rm.h * 0.45), dy=-6)
    c.edge([cr.right(0.5), (sd.x - 30, cr.cy), (sd.x - 30, sd.y + 200), (sd.x, sd.y + 200)], "depend", "argument", at=(sd.x - 36, cr.cy - 6), anchor="end", dy=-4)
    c.edge([(sd.x + sd.w, sd.y + 100), (row.x, sd.y + 100)], "compose", "_rows  0..*", at=((sd.x + sd.w + row.x) / 2 + 6, sd.y + 100), dy=-8)
    c.edge([(sd.x + sd.w, names.y + 40), (names.x, names.y + 40)], "aggregate", "_names", at=((sd.x + sd.w + names.x) / 2 + 6, names.y + 40), dy=-8)
    c.edge([(sd.x + sd.w, 395), (958, 395), (958, sg.y + 40), (sg.x, sg.y + 40)], "depend", "creates", at=(950, 389), anchor="end", dy=-4)
    c.edge([sd.bottom(0.3), ntf.top(0.3)], "assoc", "_notifier", at=(sd.x + sd.w * 0.3 - 8, (sd.y + sd.h + ntf.y) / 2 + 3), anchor="end", dy=0)
    c.edge([ntf.top(0.75), sd.bottom(0.75)], "depend", "through the queue (clients/alert_queue.py): report_sent,", at=(sd.x + sd.w * 0.75 + 8, (sd.y + sd.h + ntf.y) / 2 - 4), anchor="start", dy=0)
    c.text(sd.x + sd.w * 0.75 + 8, (sd.y + sd.h + ntf.y) / 2 + 9, "report_dropped, details_full, given_names", size=11, anchor="start", halo=True)
    c.edge([(sd.x, sd.y + sd.h - 30), (repo.cx, sd.y + sd.h - 30), repo.top(0.5)], "assoc", "_repository", at=(repo.cx + 8, sd.y + sd.h - 34), anchor="start", dy=0)
    c.note(30, 770, ["First usable client list of a router = its baseline: every device in it is learned (state known, learned true) without an alert. After that a device",
                     "not in the table and online is new and alerts once; one that goes offline everywhere and comes back alerts again, at most once in 24 hours, until",
                     "mark_known (POST from api/clients.py) or the owner removes it with forget. The table stores the maker, the last four MAC digits and the times; never a MAC or an IP."], w=1260)
    return c


@diagram
def d09_seq_probe_round():
    c = Canvas("09-seq-probe-round", 1420, 1000, "One probe round",
               "Sequence diagram: the probe loop probes every hop, stores the samples, classifies the round, tells the notifier about incident changes "
               "and publishes the live message to the dashboards.")
    c.title_bar("Sequence: one probe round (every prober.interval_seconds, 1 s by default)",
                "engine/loop.py probe_background_worker; the numbers are the order of the messages")
    sq = Seq(c, [("loop", "Probe loop", "engine/loop.py"), ("pr", "NetworkProber", "engine/prober.py"), ("repo", "DatabaseRepository", "db/"),
                 ("cl", "OutageClassifier", "engine/classifier"), ("tr", "IncidentTracker", "classifier/tracker.py"),
                 ("nt", "Notifier", "notify/"), ("ws", "ConnectionManager", "live/ws.py"), ("br", "Dashboard", "browser, /ws")],
             x0=90, x1=1330, top=64, highlight=("loop",))
    sq.msg("loop", "pr", ["execute_probe_round(", "targets, dns_probes)"], activate=True)
    sq.msg("pr", "pr", ["probe_target() per hop (ICMP, TCP or HTTP), started", "a few ms apart; probe_dns() when due"])
    sq.msg("pr", "loop", "samples: List[ProbeSample]", kind="ret", deactivate=True)
    sq.msg("loop", "repo", "insert_samples(samples)", activate=True)
    sq.msg("repo", "repo", ["buffer; every 30 s flush_samples(): INSERT samples,", "UPSERT rollup_1m, rollup_10s, rollup_15m"])
    sq.msg("repo", "loop", "", kind="ret", deactivate=True)
    sq.msg("loop", "cl", ["evaluate(samples, prober.stats)"], activate=True)
    sq.msg("cl", "cl", ["round_metrics(stats, samples, window_probes);", "load.current(ts)"])
    sq.msg("cl", "tr", ["core.step() calls", "tracker.observe(verdict, ...)"], activate=True)
    sq.frame_begin("alt", "repo", "nt", "an incident starts, escalates or ends")
    sq.msg("tr", "repo", ["create_incident() or", "resolve_incident()"])
    sq.msg("tr", "cl", "TrackerOutcome", kind="ret", deactivate=True)
    sq.msg("cl", "nt", ["on_incident_started, on_incident_escalated,", "on_incident_resolved (incident)"])
    sq.msg("cl", "cl", ["path trace task (MtrEngine) on start;", "update_incident_path_trace()"])
    sq.frame_end()
    sq.msg("cl", "loop", "SystemDiagnosis", kind="ret", deactivate=True)
    sq.frame_begin("opt", "loop", "ws", "only while a dashboard is connected (ws.active_connections)")
    sq.msg("loop", "ws", ["publish(LiveStreamMessage(timestamp, diagnosis,", "targets, **live parts))"], activate=True)
    sq.msg("ws", "ws", ["run_broadcaster() wakes:", "broadcast(message)"])
    sq.msg("ws", "br", ["JSON text over /ws", "(?delta=1: latency_tail only)"], kind="async")
    sq.msg("ws", "loop", "", kind="ret", deactivate=True)
    sq.frame_end()
    sq.msg("loop", "loop", ["_wait_for_next_round(): sleep in 0.5 s slices", "until the interval has passed"])
    sq.note("loop", ["When this host cannot send pings (probing_problem()), message 5 is not_probing(reason, fix) instead: no verdict, no incident."], dx=300)
    c.h = sq.finish()
    return c


@diagram
def d10_seq_device_poll():
    c = Canvas("10-seq-device-poll", 1440, 1000, "A poll of the ASUS router",
               "Sequence diagram: Device.run asks the AsusWrtDriver, which logs in and reads the router; the RouterMonitor grades and stores the "
               "reading and passes the client list to SeenDevices, which may ask the Notifier for a new-device alert.")
    c.title_bar("Sequence: one poll of an ASUS router (every poll_interval_seconds, 10 s by default)",
                "devices/device.py, drivers/asuswrt.py, drivers/asuswrt_parse.py, devices/monitors.py, clients/seen.py")
    sq = Seq(c, [("dv", "Device.run", "devices/device.py"), ("drv", "AsusWrtDriver", "drivers/asuswrt.py"), ("rt", "ASUS router", "its web UI (HTTP)"),
                 ("mon", "RouterMonitor", "devices/monitors.py"), ("repo", "DatabaseRepository", "db/"), ("seen", "SeenDevices", "clients/seen.py"),
                 ("nt", "Notifier", "notify/"), ("ch", "ntfy / webhooks", "external")], x0=90, x1=1350, top=64, highlight=("dv",))
    sq.msg("dv", "dv", ["sleep until the next poll", "(interval_seconds)"])
    sq.msg("dv", "dv", ["poll(force=True): one at a time (lock);", "_poll() checks enabled, missing_configuration()"])
    sq.msg("dv", "drv", "poll()", activate=True)
    sq.frame_begin("opt", "drv", "rt", "no session token yet")
    sq.msg("drv", "rt", ["POST login.cgi", "(login_authorization)"])
    sq.msg("rt", "drv", "asus_token", kind="ret")
    sq.frame_end()
    sq.msg("drv", "rt", ["POST appGet.cgi", "hook=netdev();cpu_usage();memory_usage();", "get_clientlist();uptime()"])
    sq.msg("rt", "drv", ["200 + text (the client list only when due;", "token refused: log in again, once)"], kind="ret")
    sq.msg("drv", "drv", ["parse: _parse_netdev, _parse_cpu, _parse_mem,", "_parse_client_list (a big list in a thread); build_mesh()"])
    sq.msg("drv", "dv", "PollResult(readings, missing, gaps)", kind="ret", deactivate=True)
    sq.msg("dv", "mon", "on_result(ts, result)", activate=True)
    sq.msg("mon", "mon", ["WanRates.update() -> rx / tx Mbit/s; grade CPU,", "memory, WAN load; latest_snapshot = RouterMetricsSnapshot"])
    sq.msg("mon", "repo", ["buffer_device_sample()   (waits for the next probe flush); insert_mesh_counts();", "upsert_traffic_hours()   (_Store: a failure is only logged)"])
    sq.msg("mon", "seen", ["observe(device_id, ts,", "clients, mesh)   (_tell_clients)"], activate=True)
    sq.msg("seen", "seen", ["_observe(): the first list is the baseline", "(learned, no alert); later a new online key -> Sighting"])
    sq.msg("seen", "repo", "put_seen_devices(rows)")
    sq.frame_begin("opt", "seen", "ch", "a new device, alerts.new_devices enabled, a channel exists")
    sq.msg("seen", "nt", ["schedule_devices_new(queue)", "(the sightings are in the queue)"])
    sq.msg("nt", "nt", ["AlertScheduler.schedule('device_new', due, emit):", "sent at once, or held to the end of quiet hours"])
    sq.msg("nt", "ch", "_dispatch(alert): ntfy and each webhook", kind="async")
    sq.msg("nt", "seen", "queue.report_sent(keys, at)  -> alerts_sent", kind="ret")
    sq.frame_end()
    sq.msg("seen", "mon", "", kind="ret", deactivate=True)
    sq.msg("mon", "dv", "latest_snapshot", kind="ret", deactivate=True)
    c.h = sq.finish()
    return c


@diagram
def d11_seq_alert_path():
    c = Canvas("11-seq-alert-path", 1400, 940, "The path of an alert",
               "Sequence diagram: an incident starts, the Notifier joins it to an outage, the AlertPolicy and AlertScheduler decide when it goes out, "
               "and the ntfy and webhook channels deliver it.")
    c.title_bar("Sequence: an incident becomes an alert (and later its resolved alert)",
                "classifier -> notify/notifier.py -> policy.py -> scheduler.py -> messages.py -> delivery.py, webhook.py")
    sq = Seq(c, [("cl", "OutageClassifier", "engine/classifier"), ("nt", "Notifier", "notify/notifier.py"), ("pol", "AlertPolicy", "notify/policy.py"),
                 ("sch", "AlertScheduler", "notify/scheduler.py"), ("msg", "messages", "notify/messages.py"), ("ntfy", "send_ntfy", "notify/delivery.py"),
                 ("wh", "WebhookSender", "notify/webhook.py"), ("ext", "ntfy / webhook", "external")], x0=90, x1=1310, top=64, highlight=("nt",))
    sq.msg("cl", "nt", "on_incident_started(incident)", activate=True)
    sq.msg("nt", "nt", ["skip expected (busy line) and service incidents;", "join a live outage (OutageBuilder.joins) or open one"])
    sq.msg("nt", "pol", ["passes_severity(", "min_severity)"])
    sq.msg("pol", "nt", "ok / dropped", kind="ret")
    sq.msg("nt", "sch", ["schedule('incident:<id>', due, emit)"], activate=True)
    sq.msg("sch", "pol", ["due() -> incident_time(start, severity)", "= delay_seconds, then quiet_time()"])
    sq.msg("pol", "sch", ["Timing(at, held, moved_from):", "quiet hours move `at` to their end"], kind="ret")
    sq.frame_begin("alt", "nt", "ext", "Timing.at is now, or the timer has fired")
    sq.msg("sch", "nt", "emit(timing) -> _announce_incident / _announce_outage")
    sq.msg("nt", "pol", "repeat_allowed(_started[channel, cause], now)")
    sq.msg("pol", "nt", "yes / suppressed", kind="ret")
    sq.msg("nt", "msg", ["incident_started(policy, incident, timing)", "-> Alert"])
    sq.msg("nt", "nt", ["Outbox.add(alert): one task per channel;", "a channel that fails is tried again later"])
    sq.msg("nt", "ntfy", "deliver('ntfy', alert, send_ntfy(...))")
    sq.msg("ntfy", "ext", "POST to the ntfy topic (headers, priority, tags)")
    sq.msg("nt", "wh", "deliver(id, alert, send(client, alert))")
    sq.msg("wh", "ext", ["POST json / slack / discord body;", "one retry on 5xx, 429, timeout"])
    sq.frame_else("held: the timer is set again; due() is asked again when it fires")
    sq.msg("sch", "sch", "wait for Timing.at (loop.call_later)")
    sq.frame_end()
    sq.note("nt", ["Later, on_incident_resolved(incident): the outage's resolved alert waits for the gap to pass;",
                   "quiet_time() holds it too, unless the incident was exempt (critical, critical_still)."], dx=360)
    sq.note("nt", ["Settings saved in the Alerts section call Notifier.reconfigure(): waiting alerts are timed again under the new rules."], dx=360)
    c.h = sq.finish()
    return c


@diagram
def d12_seq_http_request():
    c = Canvas("12-seq-http-request", 1360, 900, "An HTTP API request",
               "Sequence diagram: a request passes the security middleware (Host, Origin, sign-in, size), then GZip, the router, the route and the repository.")
    c.title_bar("Sequence: GET /api/incidents through the middleware to the repository",
                "main.py create_app: SecurityMiddleware outermost, then GZipMiddleware; the guards are homeguard's (pengumon/_vendor)")
    sq = Seq(c, [("cl", "Browser / client", ""), ("sec", "SecurityMiddleware", "security.py + homeguard"), ("cfg", "SecurityConfig", "the one shared object"),
                 ("gz", "GZipMiddleware", "starlette"), ("rt", "Route", "api/incidents.py"), ("st", "get_state", "state.py"),
                 ("repo", "DatabaseRepository", "db/incidents.py"), ("db", "SQLite", "WAL, 3 readers")], x0=90, x1=1270, top=64, highlight=("rt",))
    sq.msg("cl", "sec", ["GET /api/incidents?limit=100", "Cookie or Authorization: Bearer"], activate=True)
    sq.msg("sec", "sec", ["_guard_host: host_allowed() else 421", "(a browser gets a page saying what to do)"])
    sq.msg("sec", "sec", ["_guard_origin: a non-safe method must send a", "matching Origin (GET, HEAD, OPTIONS pass)"])
    sq.msg("sec", "cfg", ["_guard_auth: token_set? session_valid(cookie)", "or the Bearer / read token"], activate=True)
    sq.msg("cfg", "sec", "cookie | bearer | reader | viewer | open", kind="ret", deactivate=True)
    sq.msg("sec", "sec", ["refused: 401, 303 to /login, 403 (read token, wrong", "method), or 429 (throttled); else the size check"])
    sq.msg("sec", "gz", "app(scope, limited_receive, guarded_send)", activate=True)
    sq.msg("gz", "rt", "route matched; dependencies run", activate=True)
    sq.msg("rt", "st", ["StateDep -> get_state(connection)", "(rate_limit(...) on some routes)"])
    sq.msg("st", "rt", "AppState (empty before the lifespan ran)", kind="ret")
    sq.msg("rt", "repo", ["get_recent_incidents(limit, include_expected,", "scope)"], activate=True)
    sq.frame_begin("alt", "repo", "db", "not cached for this incidents_version")
    sq.msg("repo", "db", "SELECT ... FROM incidents (newest first)", activate=True)
    sq.msg("db", "repo", "rows", kind="ret", deactivate=True)
    sq.frame_end()
    sq.msg("repo", "rt", "List[Incident]", kind="ret", deactivate=True)
    sq.msg("rt", "rt", "with_outage_ids(repository, Rules.from_config(config), page)")
    sq.msg("rt", "gz", "response", kind="ret", deactivate=True)
    sq.msg("gz", "sec", "gzipped above 1 KiB (level 5)", kind="ret", deactivate=True)
    sq.msg("sec", "cl", ["adds the security headers (CSP, no-store for /api/)", "200 + JSON"], kind="ret", deactivate=True)
    sq.note("sec", ["POST /login and /logout take only the Host and Origin guards; a websocket (/ws) is checked by the same config before it is accepted."], dx=420)
    c.h = sq.finish()
    return c


@diagram
def d13_seq_startup():
    c = Canvas("13-seq-startup", 1400, 1240, "Start-up and shutdown",
               "Sequence diagram: pengumon run checks and migrates the database, backing it up first, then uvicorn starts the app and the lifespan registers, "
               "starts and later stops the components in order.")
    c.title_bar("Sequence: start-up order and shutdown",
                "cli.py cmd_run -> main.main() -> db/storage.check_database -> db/migrations.migrate -> uvicorn -> main.lifespan -> components.run_components")
    sq = Seq(c, [("main", "pengumon run", "cli.py -> main.main()"), ("sto", "db.storage", "check_database"),
                 ("mig", "migrate()", "db/migrations"), ("bk", "backup", "backup.py"), ("uv", "uvicorn", "pengumon.main:app"),
                 ("ls", "lifespan", "main.py"), ("rc", "run_components", "components.py"), ("co", "components", "COMPONENTS")],
             x0=90, x1=1320, top=64, highlight=("rc",))
    sq.msg("main", "main", ["tls_options(), proxy_options(), setup_logging(),", "ensure_data_dir()"])
    sq.msg("main", "sto", "check_database(db_path)", activate=True)
    sq.msg("sto", "sto", ["mkdir the data folder, temp_dir(), remove stale", "restore temp files (backup.remove_stale_restore_temps)"])
    sq.msg("sto", "mig", "asyncio.run(migrate(db_path))", activate=True)
    sq.msg("mig", "bk", "schema_of(db_path) -> (version, has_tables)", activate=True)
    sq.msg("bk", "mig", "version", kind="ret", deactivate=True)
    sq.frame_begin("alt", "sto", "bk", "version > LATEST_VERSION")
    sq.msg("mig", "sto", "DatabaseTooNew: nothing is written; exit 1 with the reason", kind="ret")
    sq.frame_else("an existing database with has_tables and version < LATEST_VERSION")
    sq.msg("mig", "bk", ["upgrade_backup(db_path, old, new)", "(before any change)"], activate=True)
    sq.msg("bk", "mig", ["backup folder (a failure: UpgradeBackupFailed,", "exit 1, the database is untouched)"], kind="ret", deactivate=True)
    sq.frame_end()
    sq.msg("mig", "mig", ["for each v<NNN> above the version: BEGIN IMMEDIATE; migrate(db);", "PRAGMA user_version=NNN; COMMIT (one transaction each)"])
    sq.msg("mig", "mig", ["incremental auto-vacuum (a one-time VACUUM) when it is not on yet;", "free pages are released after an upgrade"])
    sq.msg("mig", "sto", "schema version", kind="ret", deactivate=True)
    sq.msg("sto", "main", "", kind="ret", deactivate=True)
    sq.msg("main", "uv", "uvicorn.run('pengumon.main:app', ...)", activate=True)
    sq.msg("uv", "ls", ["imports main: create_app() (middleware,", "routers, static files); the lifespan starts"], activate=True)
    sq.msg("ls", "ls", ["grafana.configure, setup_telemetry, ensure_data_dir,", "load_config(lenient_rest=True), AppState(repository=...)"])
    sq.msg("ls", "rc", "run_components(app, config, COMPONENTS, state)", activate=True)
    sq.frame_begin("loop", "ls", "co", "register, in list order")
    sq.msg("rc", "co", ["register(ctx) -> Component | None", "(storage: repository.initialize())"])
    sq.frame_end()
    sq.msg("rc", "rc", ["app.state.pengumon = state; observe_state(state):", "request handlers and the gauges can read it now"])
    sq.frame_begin("loop", "ls", "co", "start, in list order")
    sq.msg("rc", "co", ["start(): ctx.spawn(...) the probe loop,", "device polls, broadcaster, workers"])
    sq.frame_end()
    sq.msg("rc", "ls", "yield: the app serves requests", kind="ret")
    sq.note("uv", ["... running. podman stop sends SIGTERM; uvicorn ends the lifespan (the container is killed 10 s later) ..."], dx=0)
    sq.msg("ls", "rc", "the lifespan block exits", kind="async")
    sq.msg("rc", "rc", ["cancel every spawned task and wait for all of them", "(no stop runs while a probe round or a poll still does)"])
    sq.frame_begin("loop", "ls", "co", "stop, in reverse list order")
    sq.msg("rc", "co", ["stop(): discovery, clients, services,", "settings_preview, speedtest, classifier, notify,", "probing, devices, storage (last)"])
    sq.frame_end()
    sq.msg("rc", "rc", ["observe_state(None); the AppState", "is removed from the app"])
    sq.msg("ls", "ls", ["log 'Pengumon shut down successfully.';", "telemetry.shutdown() flushes last"])
    c.h = sq.finish()
    return c


def table(c, x, y, name, cols, w=None, note=None):
    """A database table as a box: the name, then one line per column (PK marks the primary key)."""
    return c.cls(x, y, name, cols, [], stereo="«table»", w=w, size=11)


@diagram
def d14_er_probes():
    c = Canvas("14-er-probes", 1300, 800, "Data model: probe samples, rollups and the probe path",
               "Entity-relationship sketch (internal, may change): targets, samples, the three rollup tables, and the stored path.")
    c.title_bar("Data model 1 of 3: probes and the probe path  (internal, may change)",
                "src/pengumon/db/schema.py and db/migrations/ (schema v26). No FOREIGN KEY is declared: the relations are by value, kept by the code")
    pv = table(c, 30, 100, "path_versions", ["PK revision  INTEGER", "applied_at  REAL", "hop_count  INTEGER", "summary  TEXT", "hops  TEXT (json)"], w=270)
    pt = table(c, 340, 100, "path_targets", ["PK id  TEXT", "position  INTEGER", "config  TEXT (json)", "deleted_at  REAL", "updated  REAL"], w=270)
    tg = table(c, 650, 100, "targets", ["PK id  INTEGER", "key  TEXT   (= path_targets.id)"], w=250)
    sm = table(c, 960, 100, "samples", ["PK ts  REAL", "PK target  INTEGER", "ok  INTEGER", "latency_cms  INTEGER", "jitter_cms  INTEGER", "error  TEXT"], w=300)
    r10 = table(c, 960, 290, "rollup_10s", ["PK slot  INTEGER   (ts // 10)", "PK target  INTEGER", "n, ok  INTEGER", "lat_sum, lat_min, lat_max  REAL",
                                            "jit_sum  REAL, jit_n  INTEGER", "lat_p10, lat_p90  REAL"], w=300)
    r1 = table(c, 960, 470, "rollup_1m", ["PK minute  INTEGER   (ts // 60)", "PK target  INTEGER", "n, ok  INTEGER", "lat_sum, lat_min, lat_max  REAL",
                                          "jit_sum  REAL, jit_n  INTEGER", "lat_p10, lat_p90  REAL"], w=300)
    r15 = table(c, 960, 650, "rollup_15m", ["PK quarter  INTEGER   (ts // 900)", "PK target  INTEGER", "n, ok  INTEGER", "lat_sum, lat_min, lat_max  REAL",
                                            "p10_sum, p10_ok, p90_sum, p90_ok", "dead_minutes  INTEGER"], w=300)
    pe = table(c, 190, 340, "path_events", ["PK id  INTEGER", "at  REAL", "kind  TEXT", "target_id  TEXT", "old, new  TEXT", "revision  INTEGER"], w=300)
    bus = 930
    # targets 1 -- 0..* each probe table
    c.line(tg.x + tg.w, tg.y + 30, bus, tg.y + 30, sw=1.3)
    c.line(bus, sm.y + 30, bus, r15.y + 30, sw=1.3)
    for t in (sm, r10, r1, r15):
        c.edge([(bus, t.y + 30), (t.x, t.y + 30)], "plain", end="many")
    c.edge([(tg.x + tg.w, tg.y + 30), (tg.x + tg.w + 30, tg.y + 30)], "plain", start="one")
    # path_targets 1 -- 0..1 targets
    c.edge([(pt.x + pt.w, tg.y + 30), (tg.x, tg.y + 30)], "plain", "key = id", at=((pt.x + pt.w + tg.x) / 2, tg.y + 30), dy=-14, start="one", end="zero-one")
    # path_events many -- 1
    c.edge([(pe.x + pe.w * 0.2, pe.y), (pe.x + pe.w * 0.2, pv.y + pv.h)], "plain", "revision", at=(pe.x + pe.w * 0.2 + 8, pe.y - 20), anchor="start", dy=0, start="many", end="one")
    c.edge([(pe.x + pe.w * 0.8, pe.y), (pe.x + pe.w * 0.8, pt.y + pt.h)], "plain", "target_id", at=(pe.x + pe.w * 0.8 + 8, pe.y - 20), anchor="start", dy=0, start="many", end="one")
    # derived
    c.edge([sm.bottom(0.3), r10.top(0.3)], "depend", "written at each flush", at=(sm.x + sm.w * 0.3 + 8, (sm.y + sm.h + r10.y) / 2 + 3), anchor="start", dy=0)
    c.edge([sm.right(0.5), (1285, sm.cy), (1285, r1.cy), r1.right(0.5)], "depend")
    c.text(1276, (sm.cy + r1.cy) / 2, "samples -> rollup_1m", size=11, anchor="middle", rotate=-90, fill=MUTED)
    c.edge([r1.bottom(0.3), r15.top(0.3)], "depend", "15m sums the 1m rows", at=(r1.x + r1.w * 0.3 + 8, (r1.y + r1.h + r15.y) / 2 + 3), anchor="start", dy=0)
    c.note(30, 560, ["Relations are logical. Crow's foot = many, bar = one, circle = zero or one.",
                     "samples, rollup_10s, rollup_1m and rollup_15m reference targets.id; targets.key is the path hop's id",
                     "(path_targets.id). A hop removed from the path keeps its rows: path_targets.deleted_at is set and the",
                     "answers leave it out (db/path.py). Dashed arrows: rows derived by SQL at each flush of the sample buffer",
                     "(db/probes.py flush_samples); the retention component prunes each table on its own schedule."], w=760)
    c.legend(30, 735, [("depend", "derived rows"), ("plain", "relation by value")])
    return c


@diagram
def d15_er_incidents():
    c = Canvas("15-er-incidents", 1300, 960, "Data model: incidents, evidence, settings and the rest",
               "Entity-relationship sketch (internal, may change): incidents with their evidence and latency spikes, the settings store, speed tests, seen devices.")
    c.title_bar("Data model 2 of 3: incidents, settings and the rest  (internal, may change)",
                "db/schema.py, db/migrations/ (schema v26). Relations are by value; no FOREIGN KEY is declared")
    inc = table(c, 30, 100, "incidents", ["PK id  INTEGER", "start_time, end_time  REAL", "duration_seconds  REAL", "cause_code, kind, severity  TEXT", "title, description  TEXT",
                                          "affected_targets  TEXT (json list of target keys)", "resolved, expected  INTEGER", "load_pct  REAL", "path_trace  TEXT (json)",
                                          "loss_start, loss_seconds  REAL"], w=380)
    ev = table(c, 490, 100, "incident_evidence", ["PK incident_id  INTEGER", "written_at  REAL", "window_start, window_end  REAL", "resolution  TEXT"], w=330)
    evp = table(c, 490, 250, "incident_evidence_probes", ["PK incident_id  INTEGER", "PK target  INTEGER", "PK ts  REAL", "width, n, ok  INTEGER", "lat_sum, lat_min, lat_max  REAL",
                                                          "latency_ms, jitter_ms  REAL", "error  TEXT"], w=330)
    evr = table(c, 490, 440, "incident_evidence_readings", ["PK incident_id  INTEGER", "PK kind  TEXT", "PK device_id  TEXT", "PK ts  REAL", "payload  TEXT (json)"], w=330)
    ls = table(c, 30, 390, "latency_spikes", ["PK id  INTEGER", "start_time, end_time  REAL", "kind, stage  TEXT", "expected  INTEGER", "peak_ms  REAL"], w=380)
    sv = table(c, 920, 100, "settings_versions", ["PK revision  INTEGER", "applied_at  REAL", "source  TEXT", "summary  TEXT", "document  TEXT (json)"], w=350)
    sval = table(c, 920, 270, "settings_values", ["PK key  TEXT", "value  TEXT (json)", "updated  REAL"], w=350)
    si = table(c, 920, 400, "settings_items", ["PK list  TEXT", "PK id  TEXT", "position  INTEGER", "config  TEXT (json)", "updated  REAL"], w=350)
    st = table(c, 30, 590, "speed_tests", ["PK id  INTEGER", "ts, duration_s  REAL", "trigger, provider, server, status  TEXT", "down_mbps, up_mbps  REAL", "idle_ms, loaded_down_ms,",
                                           "loaded_up_ms  REAL", "wan_down_mbps, wan_up_mbps  REAL"], w=380)
    sd = table(c, 490, 600, "seen_devices", ["PK key  TEXT   (opaque client key)", "maker, mac_suffix  TEXT", "private, learned, alert_pending  INTEGER", "first_seen, last_seen  REAL",
                                             "state  TEXT   (new | known)", "known_at, alerted_at  REAL"], w=330)
    cn = table(c, 920, 590, "client_names", ["PK mac  TEXT", "name  TEXT", "updated_at  REAL"], w=350)
    mt = table(c, 920, 715, "meta", ["PK key  TEXT", "value  TEXT"], w=350)
    # relations
    c.edge([(inc.x + inc.w, inc.y + 40), (ev.x, ev.y + 40)], "plain", "id", at=((inc.x + inc.w + ev.x) / 2, inc.y + 40), dy=-6, start="one", end="zero-one")
    c.edge([ev.bottom(0.5), evp.top(0.5)], "plain", "incident_id", at=(ev.cx + 8, (ev.y + ev.h + evp.y) / 2 + 3), anchor="start", dy=0, start="one", end="many")
    c.edge([(ev.x, ev.y + 60), (ev.x - 24, ev.y + 60), (ev.x - 24, evr.y + 40), (evr.x, evr.y + 40)], "plain", start="one", end="many")
    c.text(ev.x - 30, evr.y + 30, "incident_id", size=11, anchor="end", halo=True)
    c.note(30, 840, ["Evidence tables: a copy of what the inspector shows, written for each closed incident (incidents/evidence.py).",
                     "Settings: settings_values and settings_items hold the live document, settings_versions every saved revision; secrets live in secrets.json, not here.",
                     "seen_devices keeps only the maker, the last four MAC digits and times (clients/seen.py); client_names maps a MAC to the owner's name.",
                     "meta is a key-value table for small flags (import done, key salt, baselines). Incidents refer to targets by key inside affected_targets (json)."], w=1240)
    return c


@diagram
def d16_er_devices():
    c = Canvas("16-er-devices", 1300, 880, "Data model: device readings",
               "Entity-relationship sketch (internal, may change): the readings stored per device, their rollups, events and traffic.")
    c.title_bar("Data model 3 of 3: device readings  (internal, may change)",
                "db/schema.py, db/devices.py, db/clients.py, db/traffic.py. device_id is the id of an item of the devices list (settings_items), by value")
    ds = table(c, 30, 100, "device_samples", ["PK device_id  TEXT", "PK ts  REAL", "status, error_kind, error_message  TEXT", "wan_rx_bytes, wan_tx_bytes  INTEGER", "wan_rx_mbps, wan_tx_mbps  REAL",
                                              "cpu_pct, mem_pct, cpu_temp_c  REAL", "client_count, clients_online, clients_wired  INTEGER", "clients_wifi_2g/5g/other  INTEGER", "uptime_s, wan_link_mbps  INTEGER",
                                              "model  TEXT"], w=420)
    d1 = table(c, 30, 400, "device_rollup_1m", ["PK device_id  TEXT", "PK minute  INTEGER", "wan_rx_mbps_sum/_n/_max  REAL", "cpu_pct_sum/_n/_max, mem_pct_*  REAL", "clients_*_sum/_n  INTEGER"], w=420)
    d15 = table(c, 30, 560, "device_rollup_15m", ["PK device_id  TEXT", "PK quarter  INTEGER", "(the same columns as the 1m rows)"], w=420)
    ms = table(c, 520, 100, "mesh_samples", ["PK device_id  TEXT", "PK ts  REAL", "PK node_id  TEXT", "clients  INTEGER"], w=330)
    m15 = table(c, 520, 250, "mesh_rollup_15m", ["PK device_id  TEXT", "PK quarter  INTEGER", "PK node_id  TEXT", "clients_sum, clients_n, clients_max  INTEGER"], w=330)
    ls = table(c, 520, 400, "line_samples", ["device_id  TEXT", "ts  REAL", "technology  TEXT   (docsis)", "status, error_kind, error_message  TEXT", "errors_total, errors_recent  INTEGER",
                                             "summary  TEXT", "detail  TEXT (json channels)"], w=330)
    ev = table(c, 520, 590, "device_events", ["PK id  INTEGER", "device_id  TEXT", "ts  REAL", "kind  TEXT", "detail  TEXT"], w=330)
    th = table(c, 910, 100, "traffic_hourly", ["PK device_id  TEXT", "PK hour  INTEGER", "PK client  TEXT", "up, down  INTEGER", "read_at  REAL"], w=360)
    ta = table(c, 910, 260, "traffic_apps", ["device_id, client  TEXT", "day  TEXT", "window_end  INTEGER", "read_at  REAL", "apps  TEXT (json)"], w=360)
    tah = table(c, 910, 420, "traffic_app_hours", ["PK device_id  TEXT", "PK client  TEXT", "PK window_end  INTEGER", "read_at  REAL", "apps  TEXT (json)"], w=360)
    si = table(c, 910, 590, "settings_items", ["PK list  TEXT   ('devices')", "PK id  TEXT   (= device_id)", "config  TEXT (json)"], w=360)
    c.edge([ds.bottom(0.5), d1.top(0.5)], "depend", "summed per minute", at=(ds.cx + 8, (ds.y + ds.h + d1.y) / 2 + 3), anchor="start", dy=0)
    c.edge([d1.bottom(0.5), d15.top(0.5)], "depend", "summed per quarter hour", at=(d1.cx + 8, (d1.y + d1.h + d15.y) / 2 + 3), anchor="start", dy=0)
    c.edge([ms.bottom(0.5), m15.top(0.5)], "depend", "summed per quarter hour", at=(ms.cx + 8, (ms.y + ms.h + m15.y) / 2 + 3), anchor="start", dy=0)
    c.note(30, 790, ["device_id is the id of a device in the devices list (settings_items, list 'devices'). There is no table of devices:", "a device that is removed keeps its history until retention prunes it (a warning names the orphans at start).",
                     "Dashed arrows: rollup rows derived from the raw rows (db/devices.py, db/clients.py). line_samples has no rollup: the modem's readings are kept raw."], w=1240)
    c.edge([(si.x + si.w * 0.5, si.y), (si.x + si.w * 0.5, tah.y + tah.h)], "plain", "device_id = id", at=(si.x + si.w * 0.5 + 8, (si.y + tah.y + tah.h) / 2 + 3), anchor="start", dy=0, start="one", end="many")
    return c


def pk(c, x, y, w, label, lines, **kw):
    """A package sized to its text lines."""
    return c.pkg(x, y, w, 19 + 12 + 15 * len(lines), label, lines, **kw)


@diagram
def d17_frontend_composition():
    c = Canvas("17-frontend-composition", 1400, 1010, "Front-end composition",
               "Component diagram of the dashboard page: the server side that builds it, the page core, the panel and dialog folders, the live socket and REST.")
    c.title_bar("Front-end: how the page is put together and how data arrives",
                "web/ (Python) serves the page; web/static/ holds js/, panels/<id>/, dialogs/<id>/ and themes/<id>/ (plain ES modules, no build step)")
    X1, X2, X3 = 30, 400, 900
    W1, W2, W3 = 300, 440, 470
    s1 = pk(c, X1, 90, W1, "web/ (Python)", ["ui.py discover(): the panel and dialog folders", "pages.py serve_dashboard renders index.html:", "  <body data-modules data-layout data-settings>",
                                              "assets.py: /static/v/<hash>/, panels.css", "preload.py: modulepreload list"])
    k1 = pk(c, X2, 90, W2, "js/main.js, js/session.js", ["DOMContentLoaded: initChrome, initTargets, loadDevices,", "initSettingsValues; mountLayout(await loadModules(), ctx);",
                                                          "connectWebSocket() last. session.js wraps fetch:", "a refused sign-in (401) goes to /login"])
    k2 = pk(c, X2, 245, W2, "js/panels/index.js", ["loadModules(): reads <body data-modules>, imports the dialogs", "(lazy ones on first use), then the panels, by dynamic import()"])
    k3 = pk(c, X2, 360, W2, "js/layout.js", ["mountLayout(panels, ctx): available(ctx)?  then", "panel.mount(section, ctx); the saved layout orders the cards"])
    k4 = pk(c, X2, 475, W2, "js/cards.js, js/themes.js", ["createCard({panel, root, standard, fixture}) -> { update(vm) }", "draws the standard view, or the theme's own (loadView, setLook)"])
    k5 = pk(c, X2, 640, W2, "js/live.js, js/live-delta.js", ["WebSocket /ws?delta=1; rebuildWindows() puts the latency", "windows back; a gap asks {\"resync\": true}; publishAll()"])
    k6 = pk(c, X2, 765, W2, "js/bus.js", ["subscribe(topic, fn), publish, publishIfChanged;", "one topic per key of the live message (diagnosis, targets,", "devices, line, incidents_version, settings_revision) and 'message'"])
    s2 = pk(c, X1, 245, W1, "js/ shared modules", ["state.js, dispatch.js (registerActions),", "modal.js (openModal; Back closes it),", "devices.js, targets.js, settings-values.js,", "device-feed.js, dom.js, format.js, clock.js ..."])
    s3 = pk(c, X1, 475, W1, "static/themes/<id>/ (12)", ["tokens, and optionally panels/<id>.js + .css:", "a theme's own view of a card"])
    s4 = pk(c, X1, 640, W1, "api/live.py: WS /ws", ["one JSON message per probe round", "(full, or ?delta=1: latency_tail)"])
    f2 = pk(c, X3, 90, W3, "static/dialogs/<id>/ (12)", ["access-setup add-target ai-pack alerts device-setup dossier", "layout path-editor settings sign-out target-history trace",
                                                         "dialog.js, dialog.html, dialog.css, dialog.json (lazy: actions, modals, hash, info)",
                                                         "settings/ and target-history/ are folders of modules"])
    f1 = pk(c, X3, 300, W3, "static/panels/<id>/ (12 cards)", ["diagnosis heat incidents latency line matrix", "report router services speed strips traffic",
                                                                "panel.js    default export { id, title, tab, icon, available(ctx), mount(section, ctx) }",
                                                                "model.js    fetches, keeps state, runs actions, makes the view model",
                                                                "view.js     { mount(root, ctx) -> { update(vm, prev), unmount() } }",
                                                                "panel.html, panel.css, panel.json, help.js; the model subscribes to bus topics",
                                                                "and fetches its own history over REST"])
    f1 = Box(f1.x, f1.y - 19, f1.w, f1.h + 19)
    s5 = pk(c, X3, 760, W3, "api/ (REST)", ["GET /api/devices, /api/features, /api/targets, /api/incidents,", "/api/history, /api/report, /api/settings, /api/path ...", "(api/<feature>.py, listed in api/router.py)"])
    # build the page
    c.edge([s1.right(0.4), (X2, s1.y + s1.h * 0.4)], "depend", "GET /", at=((s1.x + s1.w + X2) / 2, s1.y + s1.h * 0.4), dy=-6)
    c.edge([k1.bottom(0.5), k2.top(0.5)], "depend", "loadModules()", at=(k1.cx + 8, (k1.y + k1.h + k2.y) / 2 + 3), anchor="start", dy=0)
    c.edge([k2.bottom(0.5), k3.top(0.5)], "depend", "the panel modules", at=(k2.cx + 8, (k2.y + k2.h + k3.y) / 2 + 3), anchor="start", dy=0)
    c.edge([k2.right(0.5), (X3 - 30, k2.y + k2.h * 0.5), (X3 - 30, f2.y + f2.h * 0.8), (X3, f2.y + f2.h * 0.8)], "depend", "imports", at=(X3 - 34, k2.y + k2.h * 0.5 - 6), anchor="end", dy=0)
    c.edge([k3.right(0.5), (X3, k3.y + k3.h * 0.5)], "depend", "mount()", at=((k3.x + k3.w + X3) / 2, k3.y + k3.h * 0.5), dy=-6)
    c.edge([(X3, f1.y + f1.h - 15), (875, f1.y + f1.h - 15), (875, k4.y + k4.h * 0.5), (k4.x + k4.w, k4.y + k4.h * 0.5)], "depend", "createCard()", at=(868, k4.y + k4.h * 0.5 - 6), anchor="end", dy=0)
    c.edge([s3.right(0.5), (k4.x, s3.y + s3.h * 0.5)], "depend", "loadView()", at=((s3.x + s3.w + k4.x) / 2, s3.y + s3.h * 0.5), dy=-6)
    # live data
    c.edge([s4.right(0.5), (k5.x, s4.y + s4.h * 0.5)], "depend", "text frames", at=((s4.x + s4.w + k5.x) / 2, s4.y + s4.h * 0.5), dy=-6)
    c.edge([k5.bottom(0.5), k6.top(0.5)], "depend", "publish(topic)", at=(k5.cx + 8, (k5.y + k5.h + k6.y) / 2 + 3), anchor="start", dy=0)
    c.edge([k6.right(0.3), (888, k6.y + k6.h * 0.3), (888, f1.y + f1.h - 40), (X3, f1.y + f1.h - 40)], "depend", "subscribe()", at=(884, k6.y + k6.h * 0.3 - 6), anchor="end", dy=0)
    # REST
    c.edge([(f1.cx, f1.y + f1.h), (f1.cx, s5.y)], "depend", "fetch()", at=(f1.cx + 8, (f1.y + f1.h + s5.y) / 2 + 3), anchor="start", dy=0)
    c.edge([f2.right(0.3), (1388, f2.y + f2.h * 0.3), (1388, s5.cy), s5.right(0.5)], "depend")
    c.text(1384, (f2.cy + s5.cy) / 2, "dialogs fetch() too", size=11, rotate=-90, anchor="middle", halo=True)
    c.note(X1, 800, ["Updates: a message arrives (1 s), bus.publishIfChanged() skips", "topics whose value did not change; a hidden tab keeps only the", "newest message and publishes it when the tab is shown again."], w=300)
    return c


@diagram
def d18_frontend_update_loop():
    c = Canvas("18-frontend-update-loop", 1400, 880, "The page's update loop",
               "Sequence diagram: a live message arrives over /ws, is put back together, published on the bus and drawn by the cards; "
               "a new incidents_version makes the incidents card fetch the list over REST.")
    c.title_bar("Sequence: the dashboard's update loop (one message a second, plus REST when a version changes)",
                "js/live.js, js/live-delta.js, js/bus.js, panels/diagnosis/model.js, js/cards.js, panels/<id>/view.js, panels/incidents/")
    sq = Seq(c, [("srv", "Server", "live/ws.py, api/"), ("live", "live.js", "onmessage"), ("dl", "live-delta.js", "rebuildWindows"), ("bus", "bus.js", "topics"),
                 ("mod", "panel model", "e.g. diagnosis/model.js"), ("card", "card handle", "cards.js createCard"), ("view", "view", "view.js or theme view"),
                 ("inc", "incidents panel", "incidents/panel.js")], x0=90, x1=1320, top=64, highlight=("bus",))
    sq.msg("srv", "live", ["JSON text over /ws?delta=1", "(once a second while connected)"], kind="async", activate=True)
    sq.msg("live", "dl", "rebuildWindows(data, windows)")
    sq.frame_begin("alt", "srv", "bus", "a tail does not follow what is held (a gap)")
    sq.msg("live", "srv", ['send {"resync": true}; this message is dropped'], kind="async")
    sq.frame_else("it follows: the whole recent_latencies window is back in place")
    sq.msg("live", "bus", ["publishAll(data): publishIfChanged(topic, value) for each key", "(a list is published every time), then publish('message', data)"], activate=True)
    sq.frame_end()
    sq.end("live")
    sq.msg("bus", "mod", "calls the subscribed fn: 'diagnosis', 'targets'", activate=True)
    sq.msg("mod", "mod", ["build the view model: every value formatted;", "a part is a new object only when it changed"])
    sq.msg("mod", "card", "update(vm)", activate=True)
    sq.msg("card", "view", ["update(vm, prev)", "(a card off screen with offscreen 'defer' keeps only the latest vm)"], activate=True)
    sq.msg("view", "view", "patch the DOM nodes that changed (focus and scroll stay)")
    sq.msg("view", "card", "", kind="ret", deactivate=True)
    sq.msg("card", "mod", "", kind="ret", deactivate=True)
    sq.msg("mod", "bus", "", kind="ret", deactivate=True)
    sq.gapy(4)
    sq.frame_begin("opt", "bus", "inc", "incidents_version in the message changed")
    sq.msg("bus", "inc", "calls the subscribed fn: 'incidents_version'", activate=True)
    sq.msg("inc", "srv", ["fetch GET /api/incidents?since=...&fields=list", "and GET /api/outages, /api/latency-spikes"], activate=True)
    sq.msg("srv", "inc", "JSON (compressed above 1 KiB)", kind="ret", deactivate=True)
    sq.msg("inc", "card", "update(vm)  (the same path: card -> view -> DOM)")
    sq.msg("inc", "bus", "publish('incidents:list', list)  (the latency chart shades the incident windows)")
    sq.frame_end()
    sq.note("bus", ["A hidden tab: only topics subscribed with { every: true } are published, and only when changed; the newest message is held and published,",
                    "followed by 'tab:resumed', when the tab is shown again. A dead socket (no message for 10 s) is closed and opened again after 2 s."], dx=-60)
    c.h = sq.finish()
    return c


def build(only=(), check=False):
    out = os.path.normpath(OUT)
    os.makedirs(out, exist_ok=True)
    differing = []
    for fn in ALL:
        canvas = fn()
        if only and not any(o in fn.__name__ or o in canvas.name for o in only):
            continue
        path = os.path.join(out, canvas.name + ".svg")
        text = canvas.svg()
        if check:
            try:
                with open(path, encoding="utf-8", newline="") as f:
                    same = f.read() == text
            except OSError:
                same = False
            if not same:
                differing.append(canvas.name)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    if differing:
        print("differs from the script: " + ", ".join(differing), file=sys.stderr)
    return len(differing) + report()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--check"]
    sys.exit(1 if build(args, check="--check" in sys.argv[1:]) else 0)
