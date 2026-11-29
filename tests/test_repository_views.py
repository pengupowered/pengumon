"""The repository views: each module that is handed the repository (outside db/) names what it asks of it in a
`typing.Protocol` of its package (`<package>/repository_views.py`). Three guards: `DatabaseRepository` has every member of
every view with the same parameter names; a module's view lists every repository member that module touches; and every
module that touches the repository has a view."""

import ast
import importlib
import inspect
from pathlib import Path

import pytest

from pengumon.db.repository import DatabaseRepository

SRC = Path(__file__).resolve().parent.parent / "src" / "pengumon"
NAMES = ("repository", "repo", "_repository", "_repo")
WAITING: set = set()  # modules whose view is still to come (none)


def _view_name(rel: str) -> str:
    """The convention: a module's view is `<Module>Repository` (`<Package>Repository` for __init__.py,
    `<Package>ComponentRepository` for component.py) in its package's repository_views.py."""
    path = Path(rel)
    camel = lambda text: "".join(w.capitalize() for w in text.split("_") if w)  # noqa: E731
    if path.stem == "__init__":
        return camel(path.parent.name) + "Repository"
    if path.stem == "component":
        return camel(path.parent.name) + "ComponentRepository"
    return camel(path.stem) + "Repository"


def _views():
    """{consumer path: [its Protocol]}: the view named by the convention, in the module's package."""
    found = {}
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()  # "db/..." on Windows too
        if rel.startswith(("_vendor", "db/")) or path.name == "repository_views.py" or rel in WAITING:
            continue
        if not _touched(path):
            continue
        module = "pengumon." + ".".join(Path(rel).parent.parts) + ".repository_views"
        protocol = getattr(importlib.import_module(module), _view_name(rel), None)
        found[rel] = [protocol] if protocol is not None else []
    return found


def _touched(path: Path) -> set:
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Attribute) and not node.attr.startswith("__"):
            value = node.value
            if (isinstance(value, ast.Name) and value.id in NAMES) or (
                    isinstance(value, ast.Attribute) and value.attr in NAMES):
                names.add(node.attr)
    return names


def _members(protocol) -> dict:
    return {n: v for n, v in vars(protocol).items() if not n.startswith("_")} | {
        n: None for n in getattr(protocol, "__annotations__", {})}


VIEWS = _views()


def test_every_module_that_touches_the_repository_has_a_view():
    assert [rel for rel, protocols in VIEWS.items() if not protocols] == []


@pytest.mark.parametrize("rel", sorted(VIEWS))
def test_a_view_lists_what_its_module_calls(rel):
    listed = {n for protocol in VIEWS[rel] for n in _members(protocol)}
    assert _touched(SRC / rel) - listed == set(), f"{rel} uses repository members its view leaves out"


def test_the_database_repository_satisfies_every_view(tmp_path):
    repo = DatabaseRepository(db_path=str(tmp_path / "views.db"))
    problems = []
    for rel, protocols in VIEWS.items():
        for protocol in protocols:
            for name, declared in _members(protocol).items():
                if not hasattr(repo, name):
                    problems.append(f"{protocol.__name__}.{name}: the repository has no such member")
                    continue
                actual = getattr(DatabaseRepository, name, None)
                if inspect.isfunction(declared) and inspect.isfunction(actual):
                    want = list(inspect.signature(declared).parameters)[1:]
                    have = list(inspect.signature(actual).parameters)[1:]
                    if want != have:
                        problems.append(f"{protocol.__name__}.{name}: parameters {want} against {have}")
                    if inspect.iscoroutinefunction(declared) != inspect.iscoroutinefunction(actual):
                        problems.append(f"{protocol.__name__}.{name}: async differs")
    assert problems == []
