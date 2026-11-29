"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class DiscoveryComponentRepository(Protocol):
    """The repository as `engine/discovery/component.py` uses it."""

    async def removed_path_hops(self) -> Any: ...


class DriftRepository(Protocol):
    """The repository as `engine/discovery/drift.py` uses it."""

    async def load_path_drift(self) -> Any: ...
    async def save_path_drift(self, drift: Any) -> Any: ...
