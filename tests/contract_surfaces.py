"""The public surfaces of Pengumon, read from the live code, for tests/test_contracts.py (docs/compatibility.md says
which of them are promised). Each function returns a plain, JSON-ready dict of item name -> what the item looks like;
the test compares it with the snapshot in tests/contracts/."""

import ast
import argparse
import inspect
import re
import typing
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "pengumon"


# --- /api -----------------------------------------------------------------------------------------------------------

def _schema_type(schema: Dict[str, Any]) -> str:
    """A parameter's type as OpenAPI says it: 'integer', 'string', 'integer|string' for a union (null left out),
    'array<string>' for a list."""
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[-1]
    options = schema.get("anyOf") or schema.get("oneOf")
    if options:
        return "|".join(sorted({_schema_type(o) for o in options if o.get("type") != "null"}))
    kind = schema.get("type", "any")
    if kind == "array":
        return f"array<{_schema_type(schema.get('items', {}))}>"
    return kind


def _parameter(raw: Dict[str, Any]) -> Dict[str, Any]:
    schema = raw.get("schema", {})
    out = {"in": raw["in"], "name": raw["name"], "required": bool(raw.get("required", False)),
           "type": _schema_type(schema)}
    if "enum" in schema:
        out["enum"] = sorted(map(str, schema["enum"]))
    return out


def _walk_routes(routes):
    for route in routes:
        if hasattr(route, "original_router"):  # FastAPI wraps an included router
            yield from _walk_routes(route.original_router.routes)
        else:
            yield route


# The routes that exist for the dashboard's own screens, not for scripts: documented in api.md, but their paths and
# fields may change in any release (docs/compatibility.md). The same list is in api.md ("The dashboard's own routes").
DASHBOARD_ONLY = (
    "GET /api/settings/schema", "GET /api/settings/grafana-links",
    "POST /api/settings/preview", "GET /api/settings/preview/{preview_id}", "DELETE /api/settings/preview/{preview_id}",
    "POST /api/path/preview", "GET /api/path/preview/{preview_id}", "DELETE /api/path/preview/{preview_id}",
    "GET /api/path/drift", "POST /api/path/drift/dismiss",
    "GET /api/themes", "GET /api/oldest", "GET /api/storage", "GET /api/latency-spikes", "GET /api/brief-losses",
    "GET /api/repeats", "PUT /api/repeats/{repeat}/hidden", "DELETE /api/repeats/{repeat}/hidden",
)


def api_surface() -> Dict[str, Any]:
    """Every route as 'METHOD /path' (a websocket as 'WS /path'), with its path and query parameters. The routes come
    from the app's OpenAPI schema, plus what it leaves out on purpose: the websocket and POST /mcp. Response and
    request bodies are not part of the snapshot (docs/compatibility.md). `dashboard_only`: the route is the dashboard's own
    and may change (DASHBOARD_ONLY)."""
    from pengumon.main import create_app
    app = create_app()
    out: Dict[str, Any] = {}
    for path, operations in app.openapi()["paths"].items():
        shared = operations.get("parameters", [])
        for method, op in operations.items():
            if method == "parameters":
                continue
            params = [_parameter(p) for p in shared + op.get("parameters", []) if p["in"] in ("path", "query")]
            out[f"{method.upper()} {path}"] = {"parameters": {f"{p.pop('in')}:{p.pop('name')}": p for p in params}}
    for route in _walk_routes(app.routes):
        kind = type(route).__name__
        if kind == "APIWebSocketRoute":
            out[f"WS {route.path}"] = {"parameters": {}}
        elif kind == "APIRoute" and route.path == "/mcp" and "POST" in route.methods:
            out["POST /mcp"] = {"parameters": {}}
    for name in DASHBOARD_ONLY:
        out[name]["dashboard_only"] = True  # (a KeyError: a listed route that no longer exists)
    return out


# --- MCP ------------------------------------------------------------------------------------------------------------

def _without_descriptions(schema: Any) -> Any:
    """The schema without its help texts: their wording may change in any release (a property that is itself called
    "description" has a dict as its value and stays)."""
    if isinstance(schema, dict):
        return {k: _without_descriptions(v) for k, v in schema.items() if not (k == "description" and isinstance(v, str))}
    if isinstance(schema, list):
        return [_without_descriptions(v) for v in schema]
    return schema


def mcp_surface() -> Dict[str, Any]:
    """Every MCP tool by name with its input schema (names, types, limits, enums, which are required)."""
    from pengumon.mcp.tools import TOOLS
    return {tool.name: {"input_schema": _without_descriptions(tool.input_schema)} for tool in TOOLS}


# --- metrics --------------------------------------------------------------------------------------------------------

_UNIT_WORDS = {"s": "seconds", "By": "bytes", "%": "percent", "Mbit/s": "Mbit_per_second", "dBmV": "dBmV", "dB": "dB",
               "dBm": "dBm"}


def _prometheus_name(otel_name: str, unit: str, kind: str) -> str:
    """The name the Prometheus exporter gives an OpenTelemetry instrument (dots to underscores, the unit's word, and
    _total for a counter)."""
    name = otel_name.replace(".", "_")
    if unit in _UNIT_WORDS:
        name += "_" + _UNIT_WORDS[unit]
    return name + "_total" if kind == "counter" else name


def _dict_keys(tree: ast.AST) -> set:
    """The string-constant keys of every dict literal under `tree` (a `**spread` adds none of its own)."""
    keys = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys |= {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return keys


def _name_of(node: ast.AST):
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def _instrument_labels() -> Dict[str, set]:
    """Variable name in observability/telemetry.py -> the attribute keys passed to its .add(), .record() or .set() anywhere in
    src (the call sites name the instrument by that variable, directly or as telemetry.<name>). The attributes are a
    dict literal in the call, or a variable or attribute that the same file assigns a dict literal to (`attributes =
    {...}`, `self._attributes = {...}`), (or either side of a conditional), or that gets a key by `attributes["key"] = ...`."""
    labels: Dict[str, set] = {}
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assigned: Dict[str, set] = {}
        for node in ast.walk(tree):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            pairs = []  # (target, value); `_A, _B = {...}, {...}` pairs them up
            for target in targets:
                value = getattr(node, "value", None)
                if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) and len(target.elts) == len(value.elts):
                    pairs += list(zip(target.elts, value.elts))
                else:
                    pairs.append((target, value))
            for target, value in pairs:
                if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) \
                        and isinstance(target.slice.value, str) and _name_of(target.value):
                    assigned.setdefault(_name_of(target.value), set()).add(target.slice.value)
                elif _name_of(target) and isinstance(value, ast.Dict):
                    assigned.setdefault(_name_of(target), set()).update(_dict_keys(value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("add", "record", "set"):
                name = _name_of(node.func.value)
                if not name:
                    continue
                found = labels.setdefault(name, set())
                for arg in node.args[1:]:
                    found |= _dict_keys(arg)
                    for part in ast.walk(arg):  # also `_SENT if ok else _FAILED`
                        if _name_of(part):
                            found |= assigned.get(_name_of(part), set())
    return labels


def metrics_surface() -> Dict[str, Any]:
    """Every metric by its Prometheus name: its type and the label keys it carries. Gauges (observability.gauges.GAUGES)
    take the keys from the label dicts their collect function builds; instruments created in observability/telemetry.py
    from the literal attribute dicts at their call sites."""
    from pengumon.observability.gauges import GAUGES
    out: Dict[str, Any] = {}
    for gauge in GAUGES:
        out[gauge.prom] = {"type": "gauge", "labels": sorted(_dict_keys(_source_tree(gauge.collect)))}
        if gauge.otel:  # the OpenTelemetry export names it differently
            out.setdefault(_prometheus_name(gauge.otel, gauge.unit, "gauge"),
                           {"type": "gauge", "labels": sorted(set(out[gauge.prom]["labels"]) - set(gauge.otel_drop))})
    call_sites = _instrument_labels()
    telemetry = SRC / "observability" / "telemetry.py"
    for node in ast.parse(telemetry.read_text(encoding="utf-8")).body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr.startswith("create_")):
            kind = node.value.func.attr.removeprefix("create_")
            unit = next((k.value.value for k in node.value.keywords if k.arg == "unit"), "")
            name = _prometheus_name(node.value.args[0].value, unit, kind)
            known = out.get(name, {"type": kind, "labels": []})  # the same name as a GAUGES row: one metric, both keys
            out[name] = {"type": kind, "labels": sorted(set(known["labels"]) | call_sites.get(node.targets[0].id, set()))}
    return out


def _source_tree(function) -> ast.AST:
    import textwrap
    return ast.parse(textwrap.dedent(inspect.getsource(function)))


# --- environment variables ------------------------------------------------------------------------------------------

def _env_names() -> set:
    names = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        names |= set(re.findall(r"PENGUMON_[A-Z0-9_]*[A-Z0-9_]", text))
        # the vendored request guard builds its names as f"{prefix}_ALLOWED_HOSTS"; security.py gives it the prefix PENGUMON
        names |= {"PENGUMON_" + tail for tail in re.findall(r"\{[\w.]*prefix\}_([A-Z][A-Z0-9_]*[A-Z0-9])", text)}
    return names


def env_surface() -> Dict[str, Any]:
    """Every PENGUMON_* name written in the Python sources (and the ones the vendored guard builds from its prefix,
    which security.py sets to PENGUMON). A name ending in _ is a prefix (PENGUMON_DEVICE_<ID>_PASSWORD
    is listed as PENGUMON_DEVICE_*)."""
    return {name + "*" if name.endswith("_") else name: {"kind": "prefix" if name.endswith("_") else "variable"}
            for name in sorted(_env_names())}


def undocumented_env() -> list:
    """The names of env_surface() that neither README.md nor any docs/*.md mentions."""
    docs = "\n".join(p.read_text(encoding="utf-8") for p in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))])
    return [name for name in sorted(_env_names())
            if not re.search(re.escape(name) + ("" if name.endswith("_") else r"(?![A-Z0-9_])"), docs)]


# --- CLI ------------------------------------------------------------------------------------------------------------

def _argument(action: argparse.Action) -> Dict[str, Any]:
    out: Dict[str, Any] = {"required": bool(action.required) if action.option_strings else True}
    if action.choices is not None and not isinstance(action, argparse._SubParsersAction):
        out["choices"] = sorted(map(str, action.choices))
    if action.type is not None:
        out["type"] = getattr(action.type, "__name__", str(action.type))
    elif isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
        out["type"] = "flag"
    return out


def _parser(parser: argparse.ArgumentParser) -> Dict[str, Any]:
    out: Dict[str, Any] = {"arguments": {}, "commands": {}}
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        if isinstance(action, argparse._SubParsersAction):
            out["commands"] = {name: _parser(sub) for name, sub in action.choices.items()}
        else:
            out["arguments"]["/".join(action.option_strings) or action.dest] = _argument(action)
    return out


def cli_surface() -> Dict[str, Any]:
    """The `pengumon` command tree: each command with its options (name, required, type, choices) and subcommands."""
    from pengumon.cli import build_parser
    return _parser(build_parser())


# --- config.yaml ----------------------------------------------------------------------------------------------------

def _type_name(annotation: Any) -> str:
    origin = typing.get_origin(annotation)
    if origin is typing.Union:
        return "|".join(sorted(_type_name(a) for a in typing.get_args(annotation) if a is not type(None)))
    if origin is typing.Literal:
        return "one of " + ", ".join(sorted(map(str, typing.get_args(annotation))))
    if origin in (list, typing.List):
        return "list"
    if origin in (dict, typing.Dict):
        return "mapping"
    return getattr(annotation, "__name__", str(annotation))


def _model_keys(model, prefix: str, out: Dict[str, Any]) -> None:
    from pydantic import BaseModel
    for name, field in model.model_fields.items():
        annotation = field.annotation
        inner = annotation
        if typing.get_origin(annotation) in (list, typing.List):
            args = typing.get_args(annotation)
            inner = args[0] if args else None
        elif typing.get_origin(annotation) is typing.Union:
            args = [a for a in typing.get_args(annotation) if a is not type(None)]
            inner = args[0] if len(args) == 1 else None
        key = prefix + name
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            out[key] = {"type": "list of sections" if inner is not annotation and typing.get_origin(annotation) in (list, typing.List)
                        else "section"}
            _model_keys(inner, key + ("[]." if typing.get_origin(annotation) in (list, typing.List) else "."), out)
        else:
            out[key] = {"type": _type_name(annotation)}


def config_surface() -> Dict[str, Any]:
    """Every config.yaml key as a dotted path (a list's items as `name[].key`), with its type."""
    from pengumon.config import AppConfig
    out: Dict[str, Any] = {}
    _model_keys(AppConfig, "", out)
    return out


# --- alerts ---------------------------------------------------------------------------------------------------------

def _keyword_strings(directory: Path, keyword: str) -> set:
    """The string constants passed as `keyword=...` anywhere in the .py files of `directory`."""
    found = set()
    for path in sorted(directory.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == keyword and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str):
                found.add(node.value.value)
    return found


def alerts_surface() -> Dict[str, Any]:
    """What a webhook or ntfy alert says (docs/webhooks.md): the `event` values (every `event="..."` of pengumon.notify),
    the severities, the cause codes (the public ones an alert can carry, and the internal ones it never does), the
    fields of the `json` payload with their types, and the headers of the ntfy request."""
    import asyncio
    import httpx
    from pengumon.incidents.model import SeverityType
    from pengumon.incidents.taxonomy import ALERT_CAUSES, CAUSE_CODES
    from pengumon.notify.delivery import send_ntfy
    from pengumon.notify.webhook import Alert, json_payload

    full = Alert(event="incident_started", severity="info", title="t", message="m", priority="high", tags="x",
                 incident_id=1, cause="access_line_drop", started_at=1.0, ended_at=2.0, duration_seconds=1.0,
                 load_pct=1.0, service_id="s", page="#live", outage_id=1, drops=1, devices=[{}], expires_at=1.0, service_ids=["s"])
    payload = json_payload(full, "http://example.test")
    kinds = {str: "string", int: "integer", float: "number", list: "array", dict: "object"}
    fields = {}
    for key, value in payload.items():
        # (null when a field does not apply; the type is the one it has when it does)
        fields[key] = {"type": kinds[type(value)]}
    headers = set()

    def answer(request: httpx.Request) -> httpx.Response:
        headers.update(k.decode() for k, _ in request.headers.raw)
        return httpx.Response(200)

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            await send_ntfy(client, "http://ntfy.test/topic", "token", "http://example.test", full)
    asyncio.run(send())
    return {
        "events": sorted(_keyword_strings(SRC / "notify", "event")),
        "severities": sorted(typing.get_args(SeverityType)),
        "causes": {"public": sorted(ALERT_CAUSES), "internal": sorted(set(CAUSE_CODES) - set(ALERT_CAUSES))},
        "json": fields,
        # the headers pengumon sets itself (not the ones httpx adds), named as it sends them
        "ntfy_headers": sorted(headers - {"Host", "Accept", "Accept-Encoding", "Connection", "Content-Length", "User-Agent"}),
    }


def responses_surface() -> Dict[str, Any]:
    """The documented fields of the answers (tests/response_fields.py)."""
    from response_fields import responses_surface as read
    return read()


SURFACES = {"api": api_surface, "mcp": mcp_surface, "metrics": metrics_surface, "env": env_surface, "cli": cli_surface,
            "config": config_surface, "alerts": alerts_surface, "responses": responses_surface}
