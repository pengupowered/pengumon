"""The fields of the answers that docs/api.md documents, read from the live app on a seeded state, for the `responses`
contract (tests/contract_surfaces.py, tests/contracts/responses.json).

What is recorded: for each documented GET route, every key path of its JSON answer with the JSON types it had (lists
are walked as `[]`, the items of one list merged), but only the keys that docs/api.md names (between backticks or double
quotes). A key api.md does not name is not promised and is not in the snapshot; a key the docs name must keep its path
and its type. The state is mcp_helpers.build_state (a week of probes, an incident, a modem, a router, a service and
speed tests), so the answers are the same on every run."""

import asyncio
import json
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from httpx import ASGITransport, AsyncClient

ROOT = Path(__file__).resolve().parent.parent

# The documented routes (not the dashboard's own, contract_surfaces.DASHBOARD_ONLY) that answer on the seeded state. A route that needs more than it has (a router's traffic, a
# modem's channels, an unlock) is not here: its fields are still pinned by their own tests.
ROUTES: Tuple[str, ...] = (
    "/api/status",
    "/api/targets",
    "/api/incidents?limit=5",
    "/api/incidents/count",
    "/api/incidents/{incident_id}/inspect",
    "/api/report?days=7",
    "/api/uptime?window=24h",
    "/api/outages?hours=168",
    "/api/services",
    "/api/speedtests?hours=720",
    "/api/devices",
    "/api/devices/router",
    "/api/features",
    "/api/notifications",
    "/api/path",
    "/api/info",
)


def documented_names() -> set:
    """The key names docs/api.md puts between backticks or double quotes."""
    text = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    return set(re.findall(r"[`\"]([a-z][a-z0-9_]*)[`\"]", text))


def key_paths(value: Any, names: set, path: str = "") -> Dict[str, set]:
    """{key path: set of JSON types} of `value`, only through keys in `names`; a list is walked as `[]`."""
    out: Dict[str, set] = {}

    def kind(v):
        return ("null" if v is None else "boolean" if isinstance(v, bool) else "integer" if isinstance(v, int)
                else "number" if isinstance(v, float) else "string" if isinstance(v, str)
                else "array" if isinstance(v, list) else "object")

    def walk(v, p):
        if isinstance(v, dict):
            for key, inner in v.items():
                if key in names:
                    q = f"{p}.{key}" if p else key
                    out.setdefault(q, set()).add(kind(inner))
                    walk(inner, q)
        elif isinstance(v, list):
            for item in v:
                walk(item, p + "[]")

    walk(value, path)
    return out


async def _answers(tmp: str) -> Dict[str, Any]:
    from mcp_helpers import build_state
    from pengumon.main import app, security_config
    from pengumon.state import STATE_ATTR

    state = await build_state(Path(tmp))
    previous = getattr(app.state, STATE_ATTR, None)
    saved = {name: getattr(security_config, name) for name in ("access_token", "allowed_hosts", "allowed_origins")}
    out: Dict[str, Any] = {}
    try:
        setattr(app.state, STATE_ATTR, state)
        security_config.access_token, security_config.allowed_hosts, security_config.allowed_origins = "", [], []
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            for route in ROUTES:
                url = route.replace("{incident_id}", str(state.example_incident_id))
                response = await ac.get(url)
                assert response.status_code == 200, f"{url}: {response.status_code} {response.text[:200]}"
                out[route] = response.json()
    finally:
        setattr(app.state, STATE_ATTR, previous)
        for name, value in saved.items():
            setattr(security_config, name, value)
        await state.repository.close()
    return out


def responses_surface() -> Dict[str, Any]:
    """{route: {key path: "type|type"}} for the documented keys of each route in ROUTES."""
    names = documented_names()
    with tempfile.TemporaryDirectory() as tmp:
        answers = asyncio.run(_answers(tmp))
    return {route: {path: "|".join(sorted(types)) for path, types in sorted(key_paths(body, names).items())}
            for route, body in answers.items()}
