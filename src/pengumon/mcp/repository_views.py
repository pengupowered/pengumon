"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class ToolsRepository(Protocol):
    """The repository as `mcp/tools.py` uses it."""

    async def get_incident_by_id(self, incident_id: Any) -> Any: ...
    async def get_recent_incidents(self, limit: Any = 50, include_expected: Any = True, scope: Any = 'all') -> Any: ...
    async def get_speed_tests(self, start_time: Any, end_time: Any, limit: Any = 100) -> Any: ...
    async def speed_test_bytes(self, start_time: Any, end_time: Any) -> Any: ...
