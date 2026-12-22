"""The layer rules of docs/architecture.md, checked against the import graph read with `ast`.

Each rule names the edges (importer -> imported module) a lower layer must not have. Every import in the source counts,
also one inside a function; imports under `if TYPE_CHECKING:` do not (they never run). `from pkg import name` is an
edge to `pkg.name` when that is a module, else to `pkg`.

`ALLOWED` lists the wrong-direction edges that still exist. It may only shrink: a new edge that breaks a rule fails, and
so does an entry that no longer matches an edge (delete it, the rule holds now)."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "pengumon"

# What each wrong-direction edge waits for (every one is a security-review file or another agent's, left on purpose).
ALLOWED: dict = {}

# Foundation modules: the lowest layer, which imports no feature package.
FOUNDATION = {"secrets", "security", "paths", "timeofday", "capabilities", "models", "components", "state", "grades",
              "yamlsafe", "probe_interval"}
FEATURES = {"access", "analysis", "backup", "clients", "devices", "drivers", "engine", "incidents", "lines", "live", "mcp",
            "notify", "preview", "reports", "services", "speedtest", "web", "api", "settings", "config"}
# The vocabularies that storage (db) may import: types and rules, no behaviour that reads the database or a device.
DB_VOCABULARY = {"_vendor", "capabilities", "models", "observability", "paths", "probe_interval", "timeofday", "pengumon",
                 "db"}
DB_VOCABULARY_MODULES = {"incidents.model", "incidents.taxonomy", "incidents.loss", "incidents.brief_losses",
                         "incidents.spikes", "incidents.window", "settings.document"}
SETTINGS_BASE = {"settings.plain", "settings.document", "settings.env", "settings.general", "settings.lenient"}
OBSERVABILITY_ASSEMBLY = {"observability.gauges", "observability.module_gauges", "observability.component"}


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _modules() -> dict:
    return {_module_name(p): p for p in sorted(SRC.rglob("*.py"))}


class _Edges(ast.NodeVisitor):
    def __init__(self, module: str, is_package: bool, known: set):
        self.module, self.is_package, self.known = module, is_package, known
        self.edges: set = set()
        self._type_checking = 0

    def _base(self, node: ast.ImportFrom):
        if node.level == 0:
            return node.module
        base = self.module.split(".")
        if not self.is_package:
            base = base[:-1]
        base = base[: len(base) - (node.level - 1)]
        return ".".join(["pengumon"] + base + (node.module.split(".") if node.module else []))

    def _add(self, name: str):
        if not name.startswith("pengumon"):
            return
        name = name[len("pengumon."):] if name.startswith("pengumon.") else ""
        parts = name.split(".") if name else []
        while parts and ".".join(parts) not in self.known:
            parts.pop()
        target = ".".join(parts)
        if target and target != self.module:
            self.edges.add(target)

    def visit_Import(self, node):
        if not self._type_checking:
            for alias in node.names:
                self._add(alias.name)

    def visit_ImportFrom(self, node):
        if self._type_checking:
            return
        base = self._base(node)
        if not base:
            return
        for alias in node.names:
            candidate = f"{base}.{alias.name}"
            relative = candidate[len("pengumon."):] if candidate.startswith("pengumon.") else candidate
            self._add(candidate if relative in self.known else base)

    def visit_If(self, node):
        test = node.test
        guarded = (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
            isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")
        if guarded:
            self._type_checking += 1
            for child in node.body:
                self.visit(child)
            self._type_checking -= 1
            for child in node.orelse:
                self.visit(child)
        else:
            self.generic_visit(node)


def _graph():
    modules = _modules()
    known = set(modules)
    edges = []
    for module, path in modules.items():
        visitor = _Edges(module, path.name == "__init__.py", known)
        visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
        edges.extend((module, target) for target in sorted(visitor.edges))
    return modules, edges


def _under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def _top(name: str) -> str:
    return name.split(".")[0]


def _component_modules(modules: dict) -> set:
    """A component is a module with a top-level `async def register` (pengumon.components)."""
    found = set()
    for module, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(isinstance(n, ast.AsyncFunctionDef) and n.name == "register" for n in tree.body):
            found.add(module)
    return found


def _rules(components: set) -> list:
    return [
        ("R1", "only main imports a component module",
         lambda s, d: d in components and s != "main"),
        ("R2", "migrations import only migrations, db.legacy_samples and observability (the runner: also backup)",
         lambda s, d: _under(s, "db.migrations") and not (s == "db.migrations" and d == "backup")
         and not (_under(d, "db.migrations") or d == "db.legacy_samples" or _under(d, "observability"))),
        ("R3", "nothing outside db.migrations imports one migration module (vNNN_*)",
         lambda s, d: not _under(s, "db.migrations") and _under(d, "db.migrations")
         and d not in ("db.migrations", "db.migrations.common")),
        ("R4", "db (storage, not its component modules) imports only vocabularies",
         lambda s, d: _under(s, "db") and not _under(s, "db.migrations") and s not in components
         and _top(d) not in DB_VOCABULARY and d not in DB_VOCABULARY_MODULES),
        ("R5", "drivers import only drivers, capabilities and observability",
         lambda s, d: _under(s, "drivers") and _top(d) not in ("drivers", "capabilities", "observability", "_vendor")),
        ("R6", "foundation modules import no feature package",
         lambda s, d: _top(s) in FOUNDATION and _top(d) in FEATURES and d not in ("settings.env", "settings.general")
         and not (_top(s) == "state" and d in ("clients.names", "reports.cache"))),
        ("R7", "observability (but its gauge table and component) imports no feature package",
         lambda s, d: _top(s) == "observability" and s not in OBSERVABILITY_ASSEMBLY and _top(d) in FEATURES
         and d != "settings.env"),
        ("R8", "only api/mcp.py imports mcp",
         lambda s, d: _top(d) == "mcp" and _top(s) != "mcp" and s != "api.mcp" and d != "mcp.settings"),
        ("R9", "nothing outside api imports api, except main",
         lambda s, d: _top(d) == "api" and _top(s) not in ("api", "main")),
        ("R10", "the settings base modules import no feature package",
         lambda s, d: s in SETTINGS_BASE and _top(d) in FEATURES - {"settings"}),
    ]


def _violations():
    modules, edges = _graph()
    components = _component_modules(modules)
    found = {}
    for rule, text, broken in _rules(components):
        for source, target in edges:
            if broken(source, target):
                found[(rule, source, target)] = text
    return found


def test_every_layer_rule_holds_but_the_listed_edges():
    found = _violations()
    new = {key: text for key, text in found.items() if key not in ALLOWED}
    assert new == {}, "these imports break a layer rule (R1-R10, tests/test_layering.py): " + "; ".join(
        f"{rule} {source} -> {target} ({text})" for (rule, source, target), text in sorted(new.items()))


def test_the_allow_list_only_shrinks():
    found = _violations()
    gone = sorted(key for key in ALLOWED if key not in found)
    assert gone == [], f"these edges are gone: delete them from ALLOWED in tests/test_layering.py: {gone}"


def test_the_rules_look_at_real_modules():
    """A renamed package must not turn a rule into one that checks nothing."""
    modules, edges = _graph()
    components = _component_modules(modules)
    assert {"db.storage", "notify.component", "clients.component", "settings.component"} <= components
    assert "main" in modules and "db.migrations" in modules and "mcp.settings" in modules
    for module in DB_VOCABULARY_MODULES | SETTINGS_BASE | OBSERVABILITY_ASSEMBLY | {"settings.env", "settings.general",
                                                                                        "clients.names", "reports.cache"}:
        assert module in modules, module
    assert any(_under(s, "db.migrations") for s, _ in edges)
    assert any(s == "main" and d in components for s, d in edges)
