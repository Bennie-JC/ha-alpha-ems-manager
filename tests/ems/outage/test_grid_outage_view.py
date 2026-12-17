"""Pure grid outage view. All data is invented."""

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.outage.grid_outage_view import (
    grid_outage_view,
)

SINCE = datetime(2026, 1, 1, tzinfo=UTC)


def _outage(state, sources=None, source="phase_voltage", since=SINCE):
    return {
        "state": state,
        "since": since,
        "reason": None,
        "sources": {"phase_voltages": "good"} if sources is None else sources,
        "source": source,
    }


@pytest.mark.parametrize(
    ("state", "is_on", "detection"),
    [
        ("normal", False, "good"),
        ("suspected", False, "suspect"),
        ("flickering", False, "suspect"),
        ("partial", True, "partial"),
        ("confirmed", True, "confirmed"),
        ("recovering", False, "recovering"),
    ],
)
def test_every_state_maps(state, is_on, detection):
    view = grid_outage_view(_outage(state))
    assert (view.is_on, view.detection_state) == (is_on, detection)
    assert view.source == "phase_voltage"
    assert view.since == SINCE
    assert view.reason is None


@pytest.mark.parametrize("outage", [None, {"state": "normal", "sources": {}}])
def test_no_data_is_unknown(outage):
    view = grid_outage_view(outage)
    assert view.is_on is None
    assert (view.source, view.detection_state) == ("none", "unknown")
    assert view.reason == "no outage source found"


@pytest.mark.parametrize("state", ["normal", "confirmed", "partial"])
def test_all_sources_unknown_is_never_on(state):
    view = grid_outage_view(
        _outage(state, {"phase_voltages": "unknown", "work_mode": "unknown"})
    )
    assert view.is_on is None
    assert view.detection_state == "unknown"
    assert view.reason == "source unreadable"


def test_unexpected_source_and_state_values_are_contained():
    view = grid_outage_view(_outage("normal", source="mystery"))
    assert view.source == "none"
    assert grid_outage_view(_outage("bogus")).is_on is None
