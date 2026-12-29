"""Learned legionella cycle energy replaces the fixed 1.6 kWh (synthetic data)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_LEGIONELLA_EXTRA_KWH,
    BOILER_LEGIONELLA_LEARNED_KEY,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    teach_boiler_legionella_energy,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_ems_bridge_boiler import (
    _DUE_TOMORROW,
    SIGNAL,
    T0,
    _legionella_coord,
)

DAY0 = date(2027, 1, 1)


def _window(day: date, hour: int, hours: int = 3) -> dict[str, str]:
    start = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(hours=hours)).isoformat(),
    }


def _records(per_quarter: float, days: int = 5, hole: tuple[int, int] | None = None):
    out = []
    for n in range(days):
        rec = DayRecord(day=DAY0 + timedelta(days=n), tz_key="UTC", interval_count=96)
        series: list[float | None] = [0.0] * 96
        for i in range(40, 52):  # 10:00-13:00 every day
            series[i] = per_quarter * (n + 1)
        if hole and hole[0] == n:
            series[hole[1]] = None
        rec.role_kwh["boiler"] = series
        out.append(rec)
    return out


def _coord(windows, extra=None):
    tracker = LegionellaTracker()
    tracker.windows = windows
    return SimpleNamespace(
        legionella_tracker=tracker, ems_learned=LearnedState(extra=extra or {})
    )


def _learn(coord, records):
    teach_boiler_legionella_energy(coord, records, UTC)
    return coord.ems_learned.extra.get(BOILER_LEGIONELLA_LEARNED_KEY)


def test_three_windows_give_their_median() -> None:
    # Window energy: 12 quarters * 0.1 * (n + 1) = 1.2, 2.4, 3.6 -> median 2.4.
    coord = _coord([_window(DAY0 + timedelta(days=n), 10) for n in range(3)])
    assert _learn(coord, _records(0.1)) == {"kwh": pytest.approx(2.4), "cycles": 3}


def test_only_the_newest_three_windows_count() -> None:
    coord = _coord([_window(DAY0 + timedelta(days=n), 10) for n in range(5)])
    # newest three: 3.6, 4.8, 6.0 -> median 4.8
    assert _learn(coord, _records(0.1))["kwh"] == pytest.approx(4.8)


def test_no_window_keeps_default_of_1_6() -> None:
    coord = _coord([])
    assert _learn(coord, _records(0.1)) is None
    assert r.learned_legionella_kwh(coord) is None
    assert r.legionella_extra_kwh(coord) == BOILER_LEGIONELLA_EXTRA_KWH == 1.6


def test_out_of_range_values_are_clamped() -> None:
    low = _coord([_window(DAY0, 10)])
    assert _learn(low, _records(0.001))["kwh"] == 0.5
    high = _coord([_window(DAY0 + timedelta(days=4), 10)])
    assert _learn(high, _records(2.0))["kwh"] == 6.0
    # a stale out-of-range stored value is clamped by the reader as well
    stale = _coord([], {BOILER_LEGIONELLA_LEARNED_KEY: {"kwh": 99.0}})
    assert r.learned_legionella_kwh(stale) == 6.0


@pytest.mark.parametrize("bad", [None, "x", True, float("nan"), {}])
def test_reader_ignores_bad_stored_value(bad) -> None:
    coord = _coord([], {BOILER_LEGIONELLA_LEARNED_KEY: {"kwh": bad}})
    assert r.learned_legionella_kwh(coord) is None
    assert r.legionella_extra_kwh(coord) == 1.6


def test_partial_windows_are_not_used() -> None:
    windows = [_window(DAY0 + timedelta(days=n), 10) for n in range(3)]
    # day 1 misses a quarter inside the window: only days 0 and 2 count
    coord = _coord(windows)
    got = _learn(coord, _records(0.1, hole=(1, 45)))
    assert got == {"kwh": pytest.approx(2.4), "cycles": 2}  # median of 1.2, 3.6
    # a window past the recorded days is partial as well
    far = _coord([_window(DAY0 + timedelta(days=30), 10)])
    assert _learn(far, _records(0.1)) is None


def test_relearning_is_idempotent_and_keeps_value_without_windows() -> None:
    coord = _coord([_window(DAY0, 10)])
    _learn(coord, _records(0.1))
    first = coord.ems_learned
    teach_boiler_legionella_energy(coord, _records(0.1), UTC)
    assert coord.ems_learned is first
    coord.legionella_tracker.windows = []
    teach_boiler_legionella_energy(coord, _records(0.1), UTC)
    assert coord.ems_learned is first


def test_due_day_draw_ignores_the_learned_extra_value() -> None:
    plain = _legionella_coord(_DUE_TOMORROW)
    learned = _legionella_coord(_DUE_TOMORROW)
    learned.ems_learned = LearnedState(
        extra={BOILER_LEGIONELLA_LEARNED_KEY: {"kwh": 3.0, "cycles": 3}}
    )
    base = r.boiler_from_options(plain, SIGNAL, now=T0)
    got = r.boiler_from_options(learned, SIGNAL, now=T0)
    # The extra is no longer added to the draw (counted once, as LP heat-up).
    assert got.draw_kwh_th == base.draw_kwh_th


def test_report_shows_learned_and_default() -> None:
    plain = _legionella_coord(_DUE_TOMORROW)
    assert r.boiler_legionella_report(plain, SIGNAL, now=T0)["extra_kwh"] == {
        "learned": None,
        "default": 1.6,
        "used": 1.6,
    }
    plain.ems_learned = LearnedState(
        extra={BOILER_LEGIONELLA_LEARNED_KEY: {"kwh": 2.5, "cycles": 1}}
    )
    assert r.boiler_legionella_report(plain, SIGNAL, now=T0)["extra_kwh"] == {
        "learned": 2.5,
        "default": 1.6,
        "used": 2.5,
    }


@pytest.mark.parametrize("current", [True, False])
def test_teach_load_models_runs_the_legionella_learner(monkeypatch, current) -> None:
    """Both branches of the daily teach entry point store the learned energy."""
    from custom_components.alpha_ems_manager.ems_runtime import load_models

    records = _records(0.1)
    newest = records[-1].day.isoformat()
    coord = _coord(
        [_window(DAY0 + timedelta(days=n), 10) for n in range(3)],
        {},
    )
    coord.ems_learned = LearnedState(
        extra={}, thermal={"base": {"last_day": newest}} if current else {}
    )
    monkeypatch.setattr(load_models, "learned_days", lambda *a, **k: records)
    monkeypatch.setattr(load_models, "all_days", lambda *a, **k: [])
    monkeypatch.setattr(load_models, "entry_options", lambda c: {})
    monkeypatch.setattr(load_models, "load_days", lambda *a: [])
    monkeypatch.setattr(load_models, "learn_load_models", lambda *a: {})
    monkeypatch.setattr(load_models, "cop_samples", lambda d: [])
    monkeypatch.setattr(load_models, "teach_device_demand", lambda *a: None)
    monkeypatch.setattr(load_models, "teach_boiler_power_levels", lambda *a: None)
    monkeypatch.setattr(load_models, "teach_boiler_thermal", lambda *a: None)
    monkeypatch.setattr(load_models, "learn_rc", lambda c: False)
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.ems_runtime.learned.apply_cop_gate",
        lambda c: None,
    )
    load_models.teach_load_models(coord, datetime(2027, 1, 8, 12, tzinfo=UTC), UTC)
    assert coord.ems_learned.extra[BOILER_LEGIONELLA_LEARNED_KEY]["kwh"] == (
        pytest.approx(2.4)
    )


def _due_day_setpoints(t_max: float) -> tuple[float, list[float]]:
    """Intent setpoints over the planned row of a legionella due day."""
    from custom_components.alpha_ems_manager.const import CONF_BOILER_T_MAX_C
    from custom_components.alpha_ems_manager.ems.execution.boiler import (
        boiler_intent,
    )
    from tests.test_ems_bridge_boiler import _boiler_kw

    coord = _legionella_coord(_DUE_TOMORROW)
    inp = r.boiler_from_options(coord, {**SIGNAL, CONF_BOILER_T_MAX_C: t_max}, now=T0)
    assert inp.legionella_by_step is not None
    intent, out = None, []
    for i, kw in enumerate(_boiler_kw(inp)):
        intent = boiler_intent(
            float(kw),
            intent,
            now=T0 + timedelta(minutes=15 * i),
            low_c=inp.t_min_c,
            high_c=inp.t_max_c,
        )
        out.append(intent.setpoint_c)
    return inp.t_max_c, out


@pytest.mark.parametrize("t_max", [60.0, 65.0])
def test_legionella_due_day_setpoint_never_exceeds_clamp(t_max) -> None:
    """On a due day the written setpoint stays <= configured t_max and <= 60.

    Pins what the EMS writes; whether the device's own weekly cycle is
    affected needs the one-shot hardware check (P-2431).
    """
    limit, setpoints = _due_day_setpoints(t_max)
    assert limit <= min(t_max, 60.0)
    assert max(setpoints) > min(setpoints)  # the plan does heat on the way
    assert all(sp <= limit and sp <= 60.0 for sp in setpoints)


def test_legionella_plan_needs_t_max_of_60_so_no_setpoint_below_it() -> None:
    """A t_max below 60 C gives no boiler plan at all, hence no setpoint."""
    from custom_components.alpha_ems_manager.const import CONF_BOILER_T_MAX_C

    coord = _legionella_coord(_DUE_TOMORROW)
    options = {**SIGNAL, CONF_BOILER_T_MAX_C: 55.0}
    assert r.boiler_from_options(coord, options, now=T0) is None
