"""The `cause` values of an alert (docs/webhooks.md) are a promise (docs/compatibility.md). `ALERT_CAUSES` says which of
`CAUSE_CODES` are public; tests/contracts/alerts.json (tests/test_contracts.py) snapshots them with the events, the
severities, the json fields and the ntfy headers."""

import ast
import re
from pathlib import Path

from pengumon.incidents.taxonomy import ALERT_CAUSES, CAUSE_CODES

ROOT = Path(__file__).resolve().parent.parent
CLASSIFIER = ROOT / "src" / "pengumon" / "engine" / "classifier"
INTERNAL = {"nominal", "load_induced_latency", "speed_test", "service_unavailable"}


def _classifier_causes() -> set:
    """Every cause code the classifier's rules write as a literal (`cause="..."`, or a (kind, cause) pair)."""
    found = set()
    for path in CLASSIFIER.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        found |= set(re.findall(r'\bcause="([a-z_]+)"', text))
        found |= set(re.findall(r'\bcause, \w+ = "([a-z_]+)"', text))
        found |= set(re.findall(r'\b\w+, cause = "\w+", "([a-z_]+)"', text))
    return found


def test_every_public_cause_is_a_known_code_and_the_rest_are_the_internal_ones():
    assert set(ALERT_CAUSES) <= set(CAUSE_CODES)
    assert len(set(ALERT_CAUSES)) == len(ALERT_CAUSES)
    assert set(CAUSE_CODES) - set(ALERT_CAUSES) == INTERNAL


def test_the_classifier_writes_no_cause_that_is_neither_public_nor_internal():
    causes = _classifier_causes()
    assert causes, "the scan found no cause: it needs updating to how the rules are written"
    assert causes <= set(CAUSE_CODES)
    # The "busy" and healthy verdicts are not incidents, so no alert carries their cause; every other one is public.
    assert causes - set(ALERT_CAUSES) <= INTERNAL - {"service_unavailable"}


def test_docs_list_exactly_the_public_causes():
    docs = (ROOT / "docs" / "webhooks.md").read_text(encoding="utf-8")
    section = docs.split("`cause` is one of these codes", 1)[1].split("- `service_id`", 1)[0]
    bullets = "\n".join(line for line in section.splitlines() if line.startswith("  - `"))  # the list, not the notes
    listed = set(re.findall(r"`([a-z_]+)`", re.sub(r"\(older versions sent\s+`double_nat_congestion` for this\)", "", bullets)))
    assert listed == set(ALERT_CAUSES)
    for code in set(CAUSE_CODES) - set(ALERT_CAUSES):  # the internal ones are named once, as never sent
        assert f"`{code}`" in section.split("These nine are all of them", 1)[1]
