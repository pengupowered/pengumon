"""The two generated or checked references stay in step with the code: docs/settings-reference.md is what
scripts/settings-reference.py draws from the settings registry, and the table of docs/configuration.md lists exactly the
PENGUMON_* variables the source reads (tests/contract_surfaces.py finds them)."""

import importlib.util
import re
from pathlib import Path

from contract_surfaces import env_surface

ROOT = Path(__file__).resolve().parent.parent


def _generator():
    spec = importlib.util.spec_from_file_location("settings_reference", ROOT / "scripts" / "settings-reference.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_settings_reference_is_up_to_date():
    page = (ROOT / "docs" / "settings-reference.md").read_text(encoding="utf-8")
    assert page == _generator().render(), (
        "docs/settings-reference.md differs from the settings registry; regenerate it: "
        "scripts/test.sh --command python scripts/settings-reference.py --stdout > docs/settings-reference.md")


def test_settings_reference_names_every_registry_key():
    from pengumon.settings.registry import LISTS, SETTINGS

    page = (ROOT / "docs" / "settings-reference.md").read_text(encoding="utf-8")
    missing = [s.key for s in SETTINGS if f"`{s.key}`" not in page] + [
        spec.path for spec in LISTS.values() if f"`{spec.path}`" not in page]
    assert not missing, f"docs/settings-reference.md lacks {missing}"


def _documented_env():
    text = (ROOT / "docs" / "configuration.md").read_text(encoding="utf-8")
    section = text.split("## Environment variables", 1)[1].split("\n## ", 1)[0]
    names = set()
    for line in section.splitlines():
        if line.startswith("| `PENGUMON_"):
            for name in re.findall(r"PENGUMON_[A-Z0-9_]*[A-Z0-9_]", line.split("|")[1]):
                names.add(name + "*" if name.endswith("_") else name)
    return names


def test_configuration_lists_every_environment_variable_and_no_other():
    read = set(env_surface())
    documented = _documented_env()
    assert not read - documented, f"the Environment variables table of docs/configuration.md lacks {sorted(read - documented)}"
    assert not documented - read, f"the table names variables no source reads: {sorted(documented - read)}"
