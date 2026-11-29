"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class ClassifierRepository(Protocol):
    """The repository as `engine/classifier/__init__.py` uses it."""

    async def update_incident_path_trace(self, incident_id: Any, hops: Any) -> Any: ...


class ClassifierComponentRepository(Protocol):
    """The repository as `engine/classifier/component.py` uses it."""

    async def resolve_incident(self, incident_id: Any, end_time: Any) -> Any: ...


class TrackerRepository(Protocol):
    """The repository as `engine/classifier/tracker.py` uses it."""

    async def create_incident(self, incident: Any) -> Any: ...
    async def create_latency_spike(self, spike: Any) -> Any: ...
    async def resolve_incident(self, incident_id: Any, end_time: Any) -> Any: ...
    async def set_incident_load(self, incident_id: Any, load_pct: Any, expected: Any = False) -> Any: ...
    async def update_incident_classification(self, incident_id: Any, kind: Any, cause_code: Any, title: Any, description: Any, severity: Any) -> Any: ...
