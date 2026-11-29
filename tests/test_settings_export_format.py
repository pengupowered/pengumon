"""The settings export file is public (docs/compatibility.md): it starts with a format marker, every export of an older
1.x imports, and so does a file without the marker (an export from before it, or a config.yaml).

tests/fixtures/settings/export-without-marker.yaml is a real export of a build from before the marker (written by that
build's own export code, nothing edited). It must keep importing; never regenerate it."""

from pathlib import Path

import pytest
import yaml

from pengumon import __version__
from pengumon.settings.importer import EXPORT_FORMAT, EXPORT_KEY, EXPORT_VERSION_KEY, export_format_problem, read_settings
from settings_helpers import OWNER_SHAPED, WEBHOOKS, make_manager

OLD_EXPORT = (Path(__file__).parent / "fixtures" / "settings" / "export-without-marker.yaml").read_text(encoding="utf-8")


async def test_an_export_starts_with_a_comment_and_the_format_marker(tmp_path):
    manager, _ = await make_manager(tmp_path, OWNER_SHAPED + WEBHOOKS)
    text = manager.export_yaml()
    lines = text.splitlines()
    assert lines[0].startswith("# Pengumon settings") and lines[1].startswith("# (ntfy")
    assert lines[2] == f"{EXPORT_KEY}: {EXPORT_FORMAT}" and lines[3] == f"{EXPORT_VERSION_KEY}: {__version__}"
    assert yaml.safe_load(text)[EXPORT_KEY] == 1  # a whole number, so the first line a script reads is "pengumon_export: 1"


async def test_an_export_of_nothing_is_still_a_mapping_with_the_marker(tmp_path):
    manager, _ = await make_manager(tmp_path, "")
    data = yaml.safe_load(manager.export_yaml())
    assert data[EXPORT_KEY] == 1 and set(data) <= {EXPORT_KEY, EXPORT_VERSION_KEY}


async def test_the_marker_is_no_setting_and_gets_no_note(tmp_path):
    manager, _ = await make_manager(tmp_path, OWNER_SHAPED + WEBHOOKS)
    draft = await manager.import_yaml(manager.export_yaml())
    assert draft["notes"] == [] and EXPORT_KEY not in draft["values"] and EXPORT_VERSION_KEY not in draft["values"]
    assert read_settings({EXPORT_KEY: 1, EXPORT_VERSION_KEY: "9.9.9", "line": {"down_mbps": 100}}).notes == []


async def test_an_export_from_before_the_marker_still_imports(tmp_path):
    """The frozen file: what a build without the marker exported, read by this one, value by value."""
    manager, _ = await make_manager(tmp_path, "")
    assert EXPORT_KEY not in OLD_EXPORT
    draft = await manager.import_yaml(OLD_EXPORT)
    values = draft["values"]
    assert (values["classifier.busy_load_pct"], values["line.down_mbps"], values["line.up_mbps"],
            values["line.isp_name"], values["notifications.public_url"], values["display.theme"]) == (
        70.0, 940.0, 35.0, "Example ISP", "https://pengumon.example.com", "custom-evening")
    assert values["classifier.consecutive_failures_for_incident"] == 3 and values["privacy.client_details"] == "token"
    lists = draft["lists"]
    assert [d["id"] for d in lists["devices"]] == ["modem", "router"]
    assert [s["id"] for s in lists["services"]] == ["app1", "app2"]
    assert [d["id"] for d in lists["dns_probes"]] == ["dns_a", "dns_b"]
    assert [w["id"] for w in lists["webhooks"]] == ["Home"] and "url" not in lists["webhooks"][0]
    assert [t["id"] for t in lists["themes"]] == ["custom-evening"]
    assert draft["notes"] == [] and draft["kept"] == []
    # and an export with the marker added to the top is the same file to this build
    with_marker = f"{EXPORT_KEY}: 1\n{EXPORT_VERSION_KEY}: 0.30.0\n" + OLD_EXPORT
    assert await manager.import_yaml(with_marker) == draft


async def test_a_newer_format_is_refused_with_a_plain_message(tmp_path):
    manager, _ = await make_manager(tmp_path, "")
    with pytest.raises(ValueError, match=r"export of format 2 \(Pengumon 9\.0\.0\), newer than this Pengumon reads"):
        await manager.import_yaml(f"{EXPORT_KEY}: 2\n{EXPORT_VERSION_KEY}: 9.0.0\nline:\n  down_mbps: 100\n")
    with pytest.raises(ValueError, match="export of format 3, newer"):
        await manager.import_yaml(f"{EXPORT_KEY}: 3\n")


@pytest.mark.parametrize("marker", ["0", "-1", "'one'", "1.5", "true", "null", "[1]"])
async def test_a_marker_that_is_not_a_format_number_is_refused(tmp_path, marker):
    manager, _ = await make_manager(tmp_path, "")
    with pytest.raises(ValueError, match="line of this file must be a whole number from 1"):
        await manager.import_yaml(f"{EXPORT_KEY}: {marker}\n")


def test_the_format_check_on_its_own():
    assert export_format_problem({}) is None and export_format_problem({EXPORT_KEY: 1}) is None
    assert export_format_problem("not a mapping") is None
    assert export_format_problem({EXPORT_KEY: EXPORT_FORMAT + 1}) is not None
    # a reader that is not the import button (the one-time import, check-import) leaves the file alone too
    result = read_settings({EXPORT_KEY: EXPORT_FORMAT + 1, "line": {"down_mbps": 100}})
    assert result.document.values == {} and result.report[0]["key"] == "(file)"
