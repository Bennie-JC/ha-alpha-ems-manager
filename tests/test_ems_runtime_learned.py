"""Tests for the learned-state COP gate wiring (invented data only)."""

from __future__ import annotations

import dataclasses
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.alpha_ems_manager.ems.forecast.cop_learn import CopSample
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import learned


def _samples() -> list[CopSample]:
    out = []
    for i, t in enumerate((-3.0, -1.0, 1.0, 3.0)):
        for d in range(12):
            out.append(CopSample(date(2026, 1, 1) + timedelta(days=i * 50 + d), t, 5.0))
    return out


def test_apply_cop_gate_writes_thermal_cop():
    state = LearnedState(
        load={"x": 1}, pv={"y": 2}, thermal={"rc": {"status": "default"}}
    )
    coord = SimpleNamespace(ems_learned=state, ems_cop_samples=_samples())
    with patch.object(learned, "persist_learned") as persist:
        result = learned.apply_cop_gate(coord)
    assert result is None  # plain sync function, nothing to await
    persist.assert_called_once_with(coord)
    new = coord.ems_learned
    assert new is not state
    assert new.load == {"x": 1} and new.pv == {"y": 2}
    assert new.thermal["rc"] == {"status": "default"}
    cop = new.thermal["cop"]
    assert cop["heating"]["status"] == "learned"
    assert cop["cooling"]["status"] == "default"
    assert cop["status"] == "partial"
    assert dataclasses.is_dataclass(new)


def test_apply_cop_gate_without_samples_keeps_prior():
    coord = SimpleNamespace(ems_learned=LearnedState())
    with patch.object(learned, "persist_learned") as persist:
        learned.apply_cop_gate(coord)
    persist.assert_called_once_with(coord)
    assert coord.ems_learned.thermal["cop"]["status"] == "default"


# --- challenger gate wiring in the quarter hook (invented numbers) ---------

from datetime import UTC, datetime  # noqa: E402

from custom_components.alpha_ems_manager.ems.forecast import challenger  # noqa: E402
from custom_components.alpha_ems_manager.ems.forecast.load import (  # noqa: E402
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems_history import (  # noqa: E402
    FixedSeriesForecaster,
)

_TZ = UTC
_D0 = datetime(2026, 3, 2, tzinfo=UTC)


def _gate_coord(*, champion=2.0, challenger_kwh=1.0, attrs=True, state=None):
    coord = SimpleNamespace(
        entry=SimpleNamespace(data={}, options={}),
        ems_learned=state or LearnedState(),
        ems_store=SimpleNamespace(async_save=lambda s: coord.saves.append(s)),
        saves=[],
        _ems_issued_load={},
    )
    if attrs:
        coord._ems_issued_champion = {}
        coord._ems_issued_challenger = {}
    return coord


def _quarter(coord, start, champion=2.0, challenger_kwh=1.0, actual=1.0, raw=1.0):
    coord._ems_issued_load[start] = raw
    if hasattr(coord, "_ems_issued_champion"):
        coord._ems_issued_champion[start] = champion
        coord._ems_issued_challenger[start] = challenger_kwh
    result = SimpleNamespace(start_utc=start, energy_kwh=actual)
    learned.teach_load(coord, result, None, False, _TZ)


def _day(coord, n, quarters=96, **kw):
    for q in range(quarters):
        _quarter(coord, _D0 + timedelta(days=n, minutes=15 * q), **kw)


def test_gate_advances_once_per_completed_day_on_the_corrected_champion():
    coord = _gate_coord()
    _day(coord, 0)
    assert coord.saves == []  # day not complete yet
    assert challenger.read_gate(coord.ems_learned)["last_day"] is None
    _day(coord, 1, quarters=1)  # first quarter of the next day closes day 0
    gate = challenger.read_gate(coord.ems_learned)
    # raw issued == actual (a perfect champion on the raw series); the gate
    # follows the corrected champion (2.0), so the challenger wins the day.
    assert gate["streak"] == 1 and gate["last_day"] == "2026-03-02"
    assert len(coord.saves) == 1
    _day(coord, 1, quarters=5)  # same day again: no second update or save
    assert len(coord.saves) == 1


def test_a_day_with_too_few_quarters_leaves_the_gate_unchanged():
    start = LearnedState(
        extra={
            challenger.GATE_KEY: {
                "streak": 3,
                "last_day": "2026-03-01",
                "switched": False,
            }
        }
    )
    coord = _gate_coord(state=start)
    _day(coord, 0, quarters=challenger.MIN_SCORED_STEPS - 1)
    _day(coord, 1, quarters=1)
    assert challenger.read_gate(coord.ems_learned) == challenger.read_gate(start)


def test_accumulator_survives_a_restart_in_the_middle_of_a_day():
    coord = _gate_coord()
    _day(coord, 0, quarters=50)
    kept = LearnedState.from_dict(json.loads(json.dumps(coord.ems_learned.to_dict())))
    restarted = _gate_coord(state=kept)
    for q in range(50, 96):
        _quarter(restarted, _D0 + timedelta(minutes=15 * q))
    _day(restarted, 1, quarters=1)
    assert challenger.read_gate(restarted.ems_learned)["streak"] == 1


def test_bare_coordinator_still_learns_and_skips_the_gate():
    coord = _gate_coord(attrs=False)
    _day(coord, 0, quarters=3)
    _day(coord, 1, quarters=1)
    assert coord.ems_learned.load  # champion learning recorded
    assert "load_score_day" not in coord.ems_learned.extra
    assert coord.saves == []


def test_gate_adapter_failure_is_logged_not_raised():
    coord = _gate_coord()
    _day(coord, 0, quarters=30)
    with patch.object(learned, "advance_gate", side_effect=RuntimeError("boom")):
        _day(coord, 1, quarters=1)
    assert coord.ems_learned.load


def test_flexible_roles_leave_the_gate_untouched():
    coord = _gate_coord()
    coord.entry = SimpleNamespace(data={}, options={})
    with patch.object(learned, "flex_roles", return_value=frozenset({"airco"})):
        _day(coord, 0, quarters=3)
    assert "load_score_day" not in coord.ems_learned.extra


def test_record_issued_champion_uses_the_bucket_correction_once():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)  # bucket of 00:00 learns about x1.5
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    learned.record_issued_champion(coord, {_D0: 1.0}, _TZ)
    corrected = coord._ems_issued_champion[_D0]
    assert corrected > 1.0
    learned.record_issued_champion(coord, {_D0: 9.0}, _TZ)
    assert coord._ems_issued_champion[_D0] == corrected  # never overwritten
    bare = SimpleNamespace(entry=coord.entry, ems_learned=coord.ems_learned)
    learned.record_issued_champion(bare, {_D0: 1.0}, _TZ)  # no attribute: no raise


def test_exactly_min_scored_quarters_does_move_the_gate():
    start = LearnedState(
        extra={
            challenger.GATE_KEY: {
                "streak": 3,
                "last_day": "2026-03-01",
                "switched": False,
            }
        }
    )
    coord = _gate_coord(state=start)
    _day(coord, 0, quarters=challenger.MIN_SCORED_STEPS)
    _day(coord, 1, quarters=1)
    gate = challenger.read_gate(coord.ems_learned)
    assert gate["streak"] == 4 and gate["last_day"] == "2026-03-02"
    assert len(coord.saves) == 1
