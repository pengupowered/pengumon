"""api/common.py: the 503 a route gives while a part of the app is missing is written once, in a require_* helper."""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pengumon.api import common
from pengumon.state import AppState

API = Path(common.__file__).parent


def _missing(helper, state):
    with pytest.raises(HTTPException) as caught:
        helper(state)
    return caught.value.status_code, caught.value.detail


@pytest.mark.parametrize("helper, field, detail", [
    (common.require_repository, "repository", "Repository not initialized"),
    (common.require_devices, "devices", "Devices not initialized"),
    (common.require_prober, "prober", "Prober engine initializing"),
    (common.require_classifier, "classifier", "Classifier engine initializing"),
    (common.require_config, "config", "Settings not initialized"),
    (common.require_discovery, "discovery", "Discovery not initialized"),
    (common.require_settings, "settings", "Settings not initialized"),
    (common.require_access, "access", "The sign-in is not ready yet. Try again in a moment."),
])
def test_a_missing_part_answers_503_with_its_wording_and_a_present_one_is_returned(helper, field, detail):
    assert _missing(helper, AppState()) == (503, detail)
    part = SimpleNamespace(name=field)
    assert helper(AppState(**{field: part})) is part


def test_the_seen_devices_and_the_preview_jobs_need_the_repository_too():
    part = SimpleNamespace()
    assert _missing(common.require_seen_devices, AppState(seen_devices=part)) == (503, "Seen devices are not available")
    assert common.require_seen_devices(AppState(seen_devices=part, repository=part)) is part
    assert _missing(common.require_preview_jobs, AppState(preview=part, config=part)) == (503, "Settings not initialized")
    assert common.require_preview_jobs(AppState(preview=part, config=part, repository=part)) is part


def test_the_path_manager_needs_the_engine():
    assert _missing(common.require_path_manager, AppState()) == (503, "Engine not ready")
    manager = SimpleNamespace()
    assert common.require_path_manager(AppState(path=manager)) is manager


def test_no_route_module_writes_a_503_of_its_own():
    """So the wording stays one per part: new routes use the helpers (or the one device lookup)."""
    offenders = []
    for path in sorted(API.glob("*.py")):
        if path.name == "common.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "HTTPException":
                for keyword in node.keywords:
                    if keyword.arg == "status_code" and isinstance(keyword.value, ast.Constant) and keyword.value.value == 503:
                        offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []
