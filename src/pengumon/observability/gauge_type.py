"""What one gauge is: the `Gauge` record and the `Sample` it collects. Kept apart from the table (gauges.py) so the modules
that add gauges to the table (module_gauges.py, speedtest/gauges.py) can import the type without importing the table."""

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple, Union

Sample = Tuple[Dict[str, str], Optional[float]]


@dataclass(frozen=True)
class Gauge:
    prom: str  # Prometheus metric name
    otel: Optional[str]  # OTel instrument name; None: not exported over OTLP
    unit: str  # OTel unit
    help: str
    collect: Callable[[Any], Union[List[Sample], Awaitable[List[Sample]]]]
    otel_drop: Tuple[str, ...] = ()  # labels the Prometheus text carries that the OTel attributes leave out
