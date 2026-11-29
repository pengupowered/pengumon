"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class ManagerRepository(Protocol):
    """The repository as `access/manager.py` uses it."""

    async def get_meta(self, key: Any) -> Any: ...
    async def set_meta(self, key: Any, value: Any) -> Any: ...
