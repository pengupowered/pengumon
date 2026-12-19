"""The dashboard's logic tests (tests/ui/logic/*.test.mjs): the cards' models and the formatting, in plain Node with a small
stand-in for the page. No browser and no packages, so they take a second; docs/testing.md, "Which kind of UI test". Run by
scripts/test-ui.sh (also with --quick); skipped without Node 22 or newer."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from pengumon.grades import CRITICAL, GOOD, WARN
from pengumon.settings.schema import build_schema

LOGIC = Path(__file__).resolve().parent / "ui" / "logic"


def node_major() -> int:
    if not shutil.which("node"):
        return 0
    found = re.match(r"v(\d+)", subprocess.run(["node", "--version"], capture_output=True, text=True).stdout)
    return int(found[1]) if found else 0


pytestmark = pytest.mark.skipif(node_major() < 22, reason="needs Node 22 or newer (scripts/test-ui.sh)")


def test_the_dashboard_logic(tmp_path):
    schema = tmp_path / "schema.json"  # what GET /api/settings/schema sends: the Settings rows are built from the real one
    schema.write_text(json.dumps(build_schema()), encoding="utf-8")
    files = sorted(str(f) for f in LOGIC.glob("*.test.mjs"))
    assert files
    run = subprocess.run(["node", "--test", "--test-reporter=spec", *files], env={**os.environ, "PENGUMON_GRADES": ",".join((GOOD, WARN, CRITICAL)), "PENGUMON_SETTINGS_SCHEMA": str(schema)},
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout[-6000:] + run.stderr[-2000:]
    assert re.search(r"tests (\d+)", run.stdout) and int(re.search(r"tests (\d+)", run.stdout)[1]) >= len(files), run.stdout
