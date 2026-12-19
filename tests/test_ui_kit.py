"""tests/ui/kit and tests/ui/runner are copies: the UI test kit is shared by several apps, changed and tested in its own
repository, and copied here by its scripts/vendor.py. A copy edited here would be lost with the next one, so it must match kit.json."""

import hashlib
import json
from pathlib import Path

UI = Path(__file__).resolve().parent / "ui"
MANIFEST = json.loads((UI / "kit" / "kit.json").read_text(encoding="utf-8"))


def test_no_file_of_the_kit_was_edited_here():
    for name, digest in MANIFEST["files"].items():
        data = (UI / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(data).hexdigest() == digest, f"tests/ui/{name} was edited in place: change the kit and copy it again"


def test_nothing_else_is_in_the_kits_folders():
    found = {p.relative_to(UI).as_posix() for part in ("kit", "runner") for p in (UI / part).rglob("*") if p.is_file()}
    assert found == {*MANIFEST["files"], "kit/kit.json"}


def test_the_copy_is_of_a_commit():
    assert not MANIFEST["commit"].endswith("+dirty"), "copied from a kit with uncommitted changes"
