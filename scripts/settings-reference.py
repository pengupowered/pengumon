#!/usr/bin/env python3
"""Writes docs/settings-reference.md from the settings registry (src/pengumon/settings/registry.py).

    python3 scripts/settings-reference.py            write the page
    python3 scripts/settings-reference.py --check    write nothing; exit 1 when the page differs from what this draws
    python3 scripts/settings-reference.py --stdout   print the page

Every row is one setting of the Settings page: its config.yaml key (the key Settings > Export writes), the default, what
is allowed and what it does, all read from the registry and the pydantic models it names, so the page cannot drift
(tests/test_docs_reference.py runs the same check). Needs the packages Pengumon itself needs (pydantic), so run it in
the test image: `scripts/test.sh --command python scripts/settings-reference.py --stdout > docs/settings-reference.md`.
Nothing is fetched or sent.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "settings-reference.md"
sys.path.insert(0, str(ROOT / "src"))

STORED = {1 / 60: "seconds", 100.0: "a fraction (0.6 is 60 %)", 1e6: "a ratio (0.000001 is 1 per million)"}


def _plain(value):
    """A value as it reads in config.yaml."""
    if value is None:
        return "unset"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, (list, dict)):
        return "`" + json.dumps(value, separators=(",", ":")) + "`" if value else "empty"
    text = str(value)
    return "empty" if text == "" else text


# Defaults that come from the machine Pengumon runs on: the page names where they come from, not the value on the
# machine that generated it (that was "Etc/UTC" in the test container and "UTC" on a macOS runner).
HOST_DEFAULTS = {"general.timezone": "the server's own zone (`TZ`, else /etc/localtime, else UTC)"}


def _cell(text):
    return " ".join(str(text).replace("|", "/").split())


def _allowed(c):
    if c["choices"]:
        return " / ".join(f"`{x}`" for x in c["choices"])
    lo, hi = c["min"], c["max"]
    if lo is not None or hi is not None:
        lo_text = "" if lo is None else ("above " if c["exclusive_min"] else "") + _plain(lo)
        hi_text = "" if hi is None else _plain(hi)
        if lo is not None and hi is not None:
            return f"{lo_text} to {hi_text}"
        return f"at least {lo_text}" if lo is not None else f"at most {hi_text}"
    kind = {"integer": "whole number", "number": "number", "boolean": "true or false", "text": "text",
            "time": "time, HH:MM", "timezone": "time zone name"}.get(c["type"], c["type"])
    if c["max_length"]:
        kind += f", up to {c['max_length']} characters"
    return kind


def render() -> str:
    from pengumon.settings import registry as R

    lines = [
        "# Settings reference",
        "",
        "Every setting on the Settings page, with the `config.yaml` key it has (the key Settings > Export writes and Import "
        "reads). Defaults, ranges and choices are the ones the program enforces. **Generated** from "
        "`src/pengumon/settings/registry.py` by `scripts/settings-reference.py`; a test fails when this page is out of date, "
        "so do not edit it by hand. How the settings and `config.yaml` relate: [configuration.md](configuration.md).",
        "",
        "Values are in the units of the file. Where the page shows another unit (minutes for a time stored in seconds, "
        "percent for a fraction), the *Notes* column says so. \"Next start\" means the setting is stored at once but "
        "applies after a restart; every other setting applies as soon as it is saved.",
        "",
    ]
    for section in R.SECTIONS:
        rows = [s for s in R.SETTINGS if s.section == section.id]
        if not rows:
            continue
        lines += [f"## {section.title}", "", "| Key | Default | Allowed | What it does | Notes |", "|---|---|---|---|---|"]
        for s in rows:
            c = s.constraints()
            default = s.default()
            if s.key in HOST_DEFAULTS:
                shown = HOST_DEFAULTS[s.key]
            elif default is None and s.empty:
                default = s.empty
                shown = s.empty
            else:
                shown = _plain(default)
            notes = []
            if s.scale != 1.0:
                notes.append(f"the page shows {s.unit}; the file holds {STORED.get(s.scale, 'another unit')}")
            elif s.unit:
                notes.append(f"unit: {s.unit}")
            if s.env:
                notes.append(f"`{s.env}` overrides it")
            if not s.live:
                notes.append("Next start")
            if s.feature:
                notes.append("shown only with a router that offers it")
            lines.append(f"| `{s.key}` | {_cell(shown)} | {_cell(_allowed(c))} | {_cell(s.effect)} | {_cell('; '.join(notes))} |")
        lines.append("")

    lines += ["## Lists", "",
              "These five settings are lists of items, edited on the Settings page, exported in the same file. Each item has "
              "the fields of its model; the page and [api.md](api.md) show them.", "",
              "| Key | Page section | Holds | At most |", "|---|---|---|---|"]
    limits = {"devices": R.MAX_DEVICES, "services": R.MAX_SERVICES, "webhooks": R.MAX_WEBHOOKS,
              "dns_probes": R.MAX_DNS_PROBES}
    section_title = {s.id: s.title for s in R.SECTIONS}
    for spec in R.LISTS.values():
        lines.append(f"| `{spec.path}` | {section_title[spec.section]} | {spec.label} | {limits.get(spec.name, '')} |")
    lines.append("")

    lines += ["## Keys that are not on the Settings page", "",
              "| Key | Why |", "|---|---|"]
    for key, why in R.NOT_ON_PAGE.items():
        lines.append(f"| `{key}` | {_cell(why)} |")
    lines.append("")

    lines += ["## Secrets", "",
              "Secrets never go in the settings or in `config.yaml`. They are entered on the Settings page and kept in "
              "`secrets.json` in the data directory.", "",
              "| Secret | What it is | Environment override |", "|---|---|---|"]
    for slot in R.SECRET_SLOTS:
        lines.append(f"| `{slot.slot}` | {slot.label} | {'`' + slot.env + '`' if slot.env else ''} |")
    lines.append("")
    return "\n".join(lines) + "\n"


def main(argv) -> int:
    text = render()
    if "--stdout" in argv:
        sys.stdout.write(text)
        return 0
    if "--check" in argv:
        current = PAGE.read_text(encoding="utf-8") if PAGE.exists() else None
        if current != text:
            print(f"{PAGE.relative_to(ROOT)} differs from the registry; run scripts/settings-reference.py", file=sys.stderr)
            return 1
        return 0
    PAGE.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
