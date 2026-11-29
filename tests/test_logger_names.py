"""`pengumon.drivers` is the one logger name that docs name for users (telemetry.md and adding-a-device.md:
PENGUMON_LOG_LEVELS=pengumon.drivers=debug logs every request to a device). Every driver logs under it."""

import ast
from pathlib import Path

DRIVERS = Path(__file__).resolve().parent.parent / "src" / "pengumon" / "drivers"


def _logger_names(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ("get_logger", "getLogger") \
                and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant):
                yield arg.value
            elif isinstance(arg, ast.JoinedStr):  # f"pengumon.drivers.{driver}": its fixed beginning
                yield "".join(p.value for p in arg.values if isinstance(p, ast.Constant))


def test_every_driver_logs_under_pengumon_drivers():
    found = {p.name: list(_logger_names(p)) for p in sorted(DRIVERS.glob("*.py"))}
    names = [n for each in found.values() for n in each]
    assert names, "the scan found no logger: it needs updating to how the drivers name theirs"
    assert all(n == "pengumon.drivers" or n.startswith("pengumon.drivers.") for n in names), found
