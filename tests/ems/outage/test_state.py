"""Tests for the confirmed-outage state machine (injected clock)."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.outage.detection import (
    SourceState as S,
)
from custom_components.alpha_ems_manager.ems.outage.detection import SourceVerdict
from custom_components.alpha_ems_manager.ems.outage.state import (
    OutageState as O,
)
from custom_components.alpha_ems_manager.ems.outage.state import OutageStateMachine

GOOD = {"voltage": S.GOOD, "work_mode": S.GOOD, "ups": S.GOOD}
DOWN = {"voltage": S.BAD, "work_mode": S.BAD, "ups": S.BAD}


def test_full_outage_confirms_after_confirm_time():
    m = OutageStateMachine()
    assert m.update(0, DOWN) is O.SUSPECTED
    assert m.update(29, DOWN) is O.SUSPECTED
    assert m.update(30, DOWN) is O.CONFIRMED
    assert m.since == 30 and "voltage" in m.reason
    assert m.sources == DOWN


def test_quick_blip_never_confirms():
    m = OutageStateMachine()
    m.update(0, DOWN)
    assert m.update(10, GOOD) is O.NORMAL
    # the confirm timer restarted
    assert m.update(20, DOWN) is O.SUSPECTED
    assert m.update(45, DOWN) is O.SUSPECTED
    assert m.update(50, DOWN) is O.CONFIRMED


def test_one_phase_lost_is_partial_and_not_confirmed():
    m = OutageStateMachine()
    v = {
        "voltage": SourceVerdict(S.BAD, ("l2",)),
        "work_mode": S.GOOD,
        "ups": S.GOOD,
    }
    assert m.update(0, v) is O.PARTIAL
    assert m.update(600, v) is O.PARTIAL


def test_internet_lost_only_stays_normal():
    m = OutageStateMachine()
    s = {**GOOD, "internet": S.UNKNOWN}
    for t in (0, 60, 600):
        assert m.update(t, s) is O.NORMAL


def test_sensors_unavailable_stay_normal():
    m = OutageStateMachine()
    allunknown = dict.fromkeys(GOOD, S.UNKNOWN)
    for t in (0, 100, 1000):
        assert m.update(t, allunknown) is O.NORMAL
    assert m.update(2000, {}) is O.NORMAL


def test_one_bad_and_rest_unknown_never_confirms():
    m = OutageStateMachine()
    s = {"voltage": S.BAD, "work_mode": S.UNKNOWN, "ups": S.UNKNOWN}
    assert m.update(0, s) is O.SUSPECTED
    assert m.update(10_000, s) is O.SUSPECTED


def test_two_bad_one_unknown_confirms():
    m = OutageStateMachine()
    s = {"voltage": S.BAD, "work_mode": S.BAD, "ups": S.UNKNOWN}
    m.update(0, s)
    assert m.update(30, s) is O.CONFIRMED


def _confirmed(m):
    m.update(0, DOWN)
    assert m.update(30, DOWN) is O.CONFIRMED


def test_recovery_after_stable_window():
    m = OutageStateMachine()
    _confirmed(m)
    assert m.update(100, GOOD) is O.RECOVERING
    assert m.update(699, GOOD) is O.RECOVERING
    assert m.update(700, GOOD) is O.NORMAL


def test_confirmed_holds_while_grid_not_clearly_good():
    m = OutageStateMachine()
    _confirmed(m)
    s = {"voltage": S.GOOD, "work_mode": S.UNKNOWN, "ups": S.UNKNOWN}
    assert m.update(100, s) is O.CONFIRMED


def test_flicker_extends_window():
    m = OutageStateMachine()
    _confirmed(m)
    m.update(100, GOOD)
    assert m.update(200, DOWN) is O.FLICKERING
    assert m.update(300, GOOD) is O.RECOVERING
    # plain window would have elapsed, flicker window has not
    assert m.update(900, GOOD) is O.RECOVERING
    assert m.update(300 + 1799, GOOD) is O.RECOVERING
    assert m.update(300 + 1800, GOOD) is O.NORMAL
    # flicker flag resets afterwards
    _again = OutageStateMachine()
    _confirmed(_again)
    _again.update(100, GOOD)
    assert _again.update(700, GOOD) is O.NORMAL


def test_unknown_during_recovery_restarts_window():
    m = OutageStateMachine()
    _confirmed(m)
    m.update(100, GOOD)
    unknown = dict.fromkeys(GOOD, S.UNKNOWN)
    assert m.update(400, unknown) is O.RECOVERING
    assert m.update(700, GOOD) is O.RECOVERING
    assert m.update(1300, GOOD) is O.NORMAL


def test_parameters_are_configurable():
    m = OutageStateMachine(confirm_s=5, recovery_window_s=20, flicker_window_s=50)
    m.update(0, DOWN)
    assert m.update(5, DOWN) is O.CONFIRMED
    m.update(6, GOOD)
    assert m.update(26, GOOD) is O.NORMAL


PHASE_ONLY_BAD = {"phase_voltages": SourceVerdict(S.BAD, (1, 2, 3))}
PHASE_ONLY_GOOD = {"phase_voltages": S.GOOD}


def test_phase_only_dip_shorter_than_confirm_time_returns_to_normal():
    m = OutageStateMachine(confirm_s=30)
    m.update(0, PHASE_ONLY_BAD)
    assert m.update(29, PHASE_ONLY_BAD) is not O.CONFIRMED
    assert m.update(29.5, PHASE_ONLY_GOOD) is O.NORMAL
    # The window restarts: a new dip needs the full time again.
    m.update(40, PHASE_ONLY_BAD)
    assert m.update(69, PHASE_ONLY_BAD) is not O.CONFIRMED


def test_phase_only_confirms_after_confirm_time():
    m = OutageStateMachine(confirm_s=30)
    m.update(0, PHASE_ONLY_BAD)
    assert m.update(30, PHASE_ONLY_BAD) is O.CONFIRMED
