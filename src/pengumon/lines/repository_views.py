"""What the modules of this package ask of the repository, one `typing.Protocol` per consumer (db/repository.py is the
one implementation, handed whole to everyone): a module that takes `repository` annotates it with its own view, so the
methods it depends on are listed in one place. tests/test_repository_views.py checks that `DatabaseRepository`
satisfies each view and that no module calls a repository method its view leaves out. The parameter types are not
repeated here: db/ has them."""

from typing import Any, Protocol


class DocsisRepository(Protocol):
    """The repository as `lines/docsis.py` uses it."""

    async def get_line_error_rows(self, device_id: Any, since: Any, padding_seconds: Any = 0.0) -> Any: ...
    async def get_latest_line_sample(self, device_id: Any) -> Any: ...
    async def get_line_samples(self, device_id: Any, start_time: Any, end_time: Any, padding_seconds: Any = 0.0, bucket_seconds: Any = None) -> Any: ...


class DocsisContribRepository(Protocol):
    """The repository as `lines/docsis_contrib.py` uses it."""

    async def get_line_samples(self, device_id: Any, start_time: Any, end_time: Any, padding_seconds: Any = 0.0, bucket_seconds: Any = None) -> Any: ...
