"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class CertificatesRepository(Protocol):
    """The repository as `services/certificates.py` uses it."""

    async def get_meta(self, key: Any) -> Any: ...
    async def set_meta(self, key: Any, value: Any) -> Any: ...


class CheckerRepository(Protocol):
    """The repository as `services/checker.py` uses it (which hands it to services/certificates.py)."""

    async def create_incident(self, incident: Any) -> Any: ...
    async def get_incident_by_id(self, incident_id: Any) -> Any: ...
    async def resolve_incident(self, incident_id: Any, end_time: Any) -> Any: ...


class SummaryRepository(Protocol):
    """The repository as `services/summary.py` uses it."""

    async def service_incidents(self, limit: Any = 50, include_expected: Any = True) -> Any: ...
