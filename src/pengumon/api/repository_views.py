"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class BackupRepository(Protocol):
    """The repository as `api/backup.py` uses it."""

    db_path: Any
    async def flush_samples(self) -> Any: ...


class ClientsRepository(Protocol):
    """The repository as `api/clients.py` uses it."""

    async def get_client_counts(self, device_id: Any, start_time: Any, end_time: Any, bucket_seconds: Any) -> Any: ...
    async def get_mesh_counts(self, device_id: Any, start_time: Any, end_time: Any, bucket_seconds: Any) -> Any: ...
    def mesh_history_days(self) -> Any: ...
    def router_history_days(self) -> Any: ...


class DevicesRepository(Protocol):
    """The repository as `api/devices.py` uses it."""

    line_retention_days: Any
    def router_history_days(self) -> Any: ...
    async def get_line_error_rows(self, device_id: Any, since: Any, padding_seconds: Any = 0.0) -> Any: ...
    async def get_line_samples(self, device_id: Any, start_time: Any, end_time: Any, padding_seconds: Any = 0.0, bucket_seconds: Any = None) -> Any: ...


class HistoryRepository(Protocol):
    """The repository as `api/history.py` uses it."""

    async def get_history_answer(self, start_time: Any, end_time: Any, target_ids: Any = None, bucket_seconds: Any = None, compact: Any = False) -> Any: ...


class IncidentsRepository(Protocol):
    """The repository as `api/incidents.py` uses it."""

    async def count_incidents(self, include_expected: Any = True, scope: Any = 'all') -> Any: ...
    async def get_incident_by_id(self, incident_id: Any) -> Any: ...
    async def get_incidents_overlapping(self, since: Any, until: Any = None, include_expected: Any = True, scope: Any = 'all', limit: Any = 5000, offset: Any = 0, compact: Any = False) -> Any: ...
    async def get_recent_incidents(self, limit: Any = 50, include_expected: Any = True, scope: Any = 'all') -> Any: ...


class PathRepository(Protocol):
    """The repository as `api/path.py` uses it."""

    async def delete_path_history(self, target_id: Any) -> Any: ...
    async def path_events(self, target_id: Any = None, limit: Any = 500) -> Any: ...
    async def path_version(self, revision: Any) -> Any: ...
    async def path_versions(self) -> Any: ...


class ReportsRepository(Protocol):
    """The repository as `api/reports.py` uses it."""

    async def get_incident_by_id(self, incident_id: Any) -> Any: ...
    @property
    def incidents_version(self) -> Any: ...
    @property
    def path_changes(self) -> Any: ...


class SettingsPreviewRepository(Protocol):
    """The repository as `api/settings_preview.py` uses it."""

    async def flush_samples(self) -> Any: ...


class SpeedtestsRepository(Protocol):
    """The repository as `api/speedtests.py` uses it."""

    async def get_speed_tests(self, start_time: Any, end_time: Any, limit: Any = 100) -> Any: ...
