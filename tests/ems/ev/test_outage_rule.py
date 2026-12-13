import pytest

from custom_components.alpha_ems_manager.ems.ev.outage_rule import (
    ev_allowed_by_outage,
)
from custom_components.alpha_ems_manager.ems.outage.state import OutageState

ALLOWED = {OutageState.NORMAL}


@pytest.mark.parametrize("state", list(OutageState))
def test_only_normal_allows_the_ev(state):
    assert ev_allowed_by_outage(str(state)) is (state in ALLOWED)


def test_classification_covers_every_state():
    blocked = {s for s in OutageState if s not in ALLOWED}
    assert {s.value for s in blocked} == {
        "suspected",
        "partial",
        "confirmed",
        "recovering",
        "flickering",
    }


def test_none_is_allowed_and_unknown_is_blocked():
    assert ev_allowed_by_outage(None) is True
    assert ev_allowed_by_outage("bogus") is False
    assert ev_allowed_by_outage("") is False
