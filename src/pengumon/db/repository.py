"""The database repository: one object, composed from a mixin per domain. This file holds no SQL; a new query goes in
the domain's own module (see the guard test in tests/test_repository_composition.py)."""

from pengumon.db.brief_losses import BriefLossQueries
from pengumon.db.clients import ClientQueries
from pengumon.db.core import RepositoryCore
from pengumon.db.devices import DeviceQueries
from pengumon.db.evidence import EvidenceQueries
from pengumon.db.incidents import IncidentQueries
from pengumon.db.path import PathQueries
from pengumon.db.probes import ProbeQueries
from pengumon.db.settings import SettingsQueries
from pengumon.db.speedtests import SpeedTestQueries
from pengumon.db.spikes import SpikeQueries
from pengumon.db.targets import TargetQueries
from pengumon.db.traffic import TrafficQueries


class DatabaseRepository(
    BriefLossQueries, ClientQueries, DeviceQueries, EvidenceQueries, IncidentQueries, PathQueries, SettingsQueries,
    SpeedTestQueries, SpikeQueries, TargetQueries, TrafficQueries, ProbeQueries, RepositoryCore,
):
    """Every method callers use is defined in one of the mixins; the shared connections and caches are RepositoryCore's."""
