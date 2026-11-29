"""The compatibility promise (docs/compatibility.md) as tests: the public surfaces, read from the live code
(tests/contract_surfaces.py), must equal their snapshots in tests/contracts/. A removed or changed item breaks the
promise, so it fails with that message; an added one fails too, so that every addition shows up in review as a change
of a snapshot file. To accept additions: PENGUMON_UPDATE_CONTRACTS=1 scripts/test.sh tests/test_contracts.py
(docs/testing.md)."""

import json
import os

import pytest

from contract_surfaces import ROOT, SURFACES, undocumented_env

SNAPSHOTS = ROOT / "tests" / "contracts"
UPDATE_COMMAND = "PENGUMON_UPDATE_CONTRACTS=1 scripts/test.sh tests/test_contracts.py"
MAX_LINES = 40


SEP = " | "


def flatten(value, path=()):
    """{path: leaf}, the path joined with " | ". Dicts are walked. A list of plain values is a set of members, one leaf
    each, so that adding a label or an enum value reads as an addition, except `required`, which is one leaf (a new
    required field breaks callers). An empty dict or list is a leaf `{}` or `[]`: it records that the item exists."""
    if isinstance(value, dict) and value:
        out = {}
        for key, inner in value.items():
            out.update(flatten(inner, path + (str(key),)))
        return out
    if isinstance(value, list) and value and (not path or path[-1] != "required") \
            and all(not isinstance(v, (dict, list)) for v in value):
        return {SEP.join(path + (json.dumps(v),)): "member" for v in value}
    return {SEP.join(path): json.dumps(value, sort_keys=True)}


def _placeholder_only(leaves, other):
    """The keys of `leaves` that are an empty `{}` or `[]` standing for an item that `other` fills in (or the reverse)."""
    return {k for k, v in leaves.items() if v in ("{}", "[]") and any(o.startswith(k + SEP) for o in other)}


def compare(live, snapshot):
    """(removed, changed, added) between two surfaces, by the leaves of flatten()."""
    now, before = flatten(live), flatten(snapshot)
    skip = _placeholder_only(now, before) | _placeholder_only(before, now)
    now, before = {k: v for k, v in now.items() if k not in skip}, {k: v for k, v in before.items() if k not in skip}
    show = lambda k, d: k if d[k] == "member" else f"{k} = {d[k]}"
    removed = [show(k, before) for k in sorted(before.keys() - now.keys())]
    changed = [f"{k}: was {before[k]}, now {now[k]}" for k in sorted(before.keys() & now.keys()) if before[k] != now[k]]
    added = [show(k, now) for k in sorted(now.keys() - before.keys())]
    return removed, changed, added


def render(surface) -> str:
    return json.dumps(surface, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _lines(items):
    shown = items[:MAX_LINES]
    return "\n".join(f"  - {i}" for i in shown) + (f"\n  ... and {len(items) - MAX_LINES} more" if len(items) > MAX_LINES else "")


@pytest.mark.parametrize("name", sorted(SURFACES))
def test_the_public_surface_matches_its_snapshot(name):
    live = SURFACES[name]()
    path = SNAPSHOTS / f"{name}.json"
    if os.environ.get("PENGUMON_UPDATE_CONTRACTS"):
        path.write_text(render(live), encoding="utf-8")
        return
    assert path.exists(), f"{path.name} is missing: create it with {UPDATE_COMMAND}"
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    removed, changed, added = compare(live, snapshot)
    problems = []
    if removed or changed:
        problems.append(
            f"The {name} surface lost or changed things that 1.x promises to keep. This breaks the compatibility promise "
            "in docs/compatibility.md: do not remove or rename a public item, deprecate it (keep the old one working with a "
            "warning in the log, list it under \"Deprecated\" in CHANGELOG.md).\n"
            + (f" Removed:\n{_lines(removed)}\n" if removed else "") + (f" Changed:\n{_lines(changed)}\n" if changed else ""))
    if added:
        problems.append(
            f"The {name} surface has new items. Additions are allowed in a minor release, but must be deliberate: "
            f"update the snapshot with one command and commit tests/contracts/{name}.json:\n  {UPDATE_COMMAND}\n"
            f" Added:\n{_lines(added)}")
    assert not problems, "\n\n".join(problems)


def test_every_environment_variable_is_documented():
    missing = undocumented_env()
    assert not missing, f"README.md or docs/ must mention these PENGUMON_* variables: {missing}"


@pytest.mark.skipif(bool(os.environ.get("PENGUMON_UPDATE_CONTRACTS")), reason="the snapshots are being rewritten by other tests")
def test_the_snapshots_are_sorted_readable_json():
    for path in sorted(SNAPSHOTS.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        assert text == render(json.loads(text)), f"{path.name} is not the canonical form: regenerate it with {UPDATE_COMMAND}"
    assert {p.stem for p in SNAPSHOTS.glob("*.json")} == set(SURFACES), "a snapshot without a surface, or the reverse"


def test_compare_names_what_was_removed_changed_and_added():
    removed, changed, added = compare({"a": {"x": 1, "y": 2}, "n": {"k": "v"}}, {"a": {"x": 1, "y": 3}, "gone": {"k": "v"}})
    assert (removed, changed, added) == (['gone | k = "v"'], ["a | y: was 3, now 2"], ['n | k = "v"'])


def test_compare_reads_list_members_as_additions_and_removals_and_required_as_one_value():
    before = {"t": {"labels": ["a", "b"], "required": ["x"], "none": {}, "route": {}}}
    live = {"t": {"labels": ["b", "c"], "required": ["x", "y"], "none": {"now": {"k": 1}}}}
    assert compare(live, before) == (['t | labels | "a"', "t | route = {}"], ['t | required: was ["x"], now ["x", "y"]'],
                                     ['t | labels | "c"', "t | none | now | k = 1"])


def test_api_md_lists_exactly_the_dashboards_own_routes():
    """The list in docs/api.md and DASHBOARD_ONLY are one list: a route is not "may change" in one and public in the other."""
    from contract_surfaces import DASHBOARD_ONLY
    text = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    section = text.split("## The dashboard's own routes", 1)[1].split("\n## ", 1)[0]
    listed = {f"{m} {p.replace('{id}', '{preview_id}')}" for m, p in
              __import__("re").findall(r"`(GET|POST|PUT|DELETE) (/api/[a-z/{}\-]+)`", section)}
    assert listed == set(DASHBOARD_ONLY)


def test_the_response_snapshot_holds_no_dashboard_only_route():
    from contract_surfaces import DASHBOARD_ONLY
    paths = {p.split(" ", 1)[1] for p in DASHBOARD_ONLY}
    snapshot = json.loads((SNAPSHOTS / "responses.json").read_text(encoding="utf-8"))
    assert not {r for r in snapshot if r.split("?")[0] in paths}
