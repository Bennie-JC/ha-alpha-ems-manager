"""``start_refused`` gap records (#4806): record only.

Mode: shadow. The record code never touches a write path or the plan: the same
refused start (28-12 line, ``deadman_not_short``) gives the same write list,
control events, dead-man state and execution record with the record code
absent (``_note_start_refused`` stubbed out) and present, and the same
synthetic night problem gives the same battery rows and reserve.
"""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    START_REFUSAL_ZERO_SETPOINT,
    START_REFUSED_EXPLANATION,
    START_REFUSED_EXPLANATION_FALLBACK,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_beta24_live_charge import LiveSurface
from .test_deadman_review_after_stop import _refusals, _start_after_a_stop
from .test_investment_plan_unchanged import _night_problem, _wear


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


def _starts(coordinator) -> list[dict]:
    return [
        r for r in coordinator.dispatch_gap_report if r.get("kind") == "start_refused"
    ]


async def _refused_night(hass, config_data, frank, live_surface, monkeypatch, *, on):
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    real = AlphaEmsCoordinator._note_start_refused
    if not on:
        monkeypatch.setattr(
            AlphaEmsCoordinator, "_note_start_refused", lambda *args: None
        )
    try:
        return await _start_after_a_stop(
            hass,
            config_data,
            frank,
            live_surface,
            monkeypatch,
            guard=False,
            rest_landed=True,
        )
    finally:
        monkeypatch.setattr(AlphaEmsCoordinator, "_note_start_refused", real)


async def test_refused_start_files_one_record_through_the_start_path(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1: the real start gate refuses with deadman_not_short."""
    coordinator, _ = await _refused_night(
        hass, config_data, frank, live_surface, monkeypatch, on=True
    )
    records = _starts(coordinator)
    assert "deadman_not_short" in _refusals(coordinator)
    assert len(records) == 1
    record = records[0]
    assert record["reason"] == "deadman_not_short"
    assert record["explanation"] == START_REFUSED_EXPLANATION["deadman_not_short"]
    datetime.fromisoformat(record["quarter_start"])
    assert datetime.fromisoformat(record["quarter_start"]).minute % 15 == 0
    assert datetime.fromisoformat(record["quarter_start"]).second == 0


@pytest.mark.parametrize("on", [False, True])
async def test_record_code_changes_no_write_and_no_state(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, on
) -> None:
    """AC-6: identical write list, events and dead-man state, record absent/present.

    Each mode runs on a fresh coordinator (a second run in one test inherits the
    first one's dead-man state), and both must give the same fixed signature.
    """
    coordinator, written = await _refused_night(
        hass, config_data, frank, live_surface, monkeypatch, on=on
    )
    assert len(_starts(coordinator)) == (1 if on else 0)
    assert written == []
    assert _refusals(coordinator) == ["deadman_not_short"]
    assert coordinator._deadman_fallback_since is not None
    assert coordinator.store.execution_record is None


def test_night_plan_rows_and_reserve_are_unchanged() -> None:
    """AC-6: the planner does not read the record code; solving is deterministic."""
    first = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    second = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert float(first.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(first.charge_ac_kwh, second.charge_ac_kwh)
    assert np.array_equal(first.discharge_ac_kwh, second.discharge_ac_kwh)
    assert np.array_equal(first.soc_kwh, second.soc_kwh)
    assert first.emergency_floor_kwh == second.emergency_floor_kwh
    assert first.physical_floor_kwh == second.physical_floor_kwh


def _bare_coordinator():
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator._control_events = []
    coordinator._dispatch_gap_records = []
    return coordinator


def test_repeated_refusal_same_quarter_and_reason_adds_no_duplicate() -> None:
    """AC-2."""
    coordinator = _bare_coordinator()
    t = datetime(2026, 12, 28, 18, 1, tzinfo=UTC)
    coordinator._note_start_refusal(t, "deadman_not_short")
    coordinator._note_start_refusal(t.replace(minute=7), "deadman_not_short")
    assert len(coordinator._dispatch_gap_records) == 1
    # Next quarter: a new record.
    coordinator._note_start_refusal(t.replace(minute=16), "deadman_not_short")
    assert len(coordinator._dispatch_gap_records) == 2
    assert len(coordinator._control_events) == 3


def test_other_reasons_get_their_own_record_and_a_fallback_sentence() -> None:
    """AC-3: every reason of the start branch gets a record with its reason."""
    coordinator = _bare_coordinator()
    t = datetime(2026, 12, 28, 18, 1, tzinfo=UTC)
    reasons = [
        "deadman_not_short",
        START_REFUSAL_ZERO_SETPOINT,
        "sign_mismatch",
        "no_setpoint",
        "cutoff_below_inverter",
        "mode1_floor_unreadable_made_up",
    ]
    for reason in reasons:
        coordinator._note_start_refusal(t, reason)
    got = {r["reason"]: r for r in coordinator._dispatch_gap_records}
    assert set(got) == set(reasons)
    assert all(r["kind"] == "start_refused" for r in got.values())
    assert got["mode1_floor_unreadable_made_up"]["explanation"] == (
        START_REFUSED_EXPLANATION_FALLBACK
    )
    for reason in reasons[:-1]:
        assert got[reason]["explanation"] == START_REFUSED_EXPLANATION[reason]
    assert all(r["quarter_start"] == "2026-12-28T18:00:00+00:00" for r in got.values())
