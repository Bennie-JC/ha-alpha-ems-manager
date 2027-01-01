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
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_HEATING,
    cop_heating,
)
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
_COP = cop_heating(r.BOILER_AMBIENT_C, DEFAULT_COP_HEATING)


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


def test_due_day_draw_carries_the_learned_extra_value_as_expected_load() -> None:
    plain = _legionella_coord(_DUE_TOMORROW)
    learned = _legionella_coord(_DUE_TOMORROW)
    learned.ems_learned = LearnedState(
        extra={BOILER_LEGIONELLA_LEARNED_KEY: {"kwh": 3.0, "cycles": 3}}
    )
    base = r.boiler_from_options(plain, SIGNAL, now=T0)
    got = r.boiler_from_options(learned, SIGNAL, now=T0)
    # Expected cycle energy rides on the due-day draw: learned first, else default.
    assert sum(got.draw_kwh_th) - sum(base.draw_kwh_th) == pytest.approx(
        (3.0 - 1.6) * _COP
    )
    assert sum(got.legionella_expected_kwh) == pytest.approx(3.0 * _COP)
    assert sum(base.legionella_expected_kwh) == pytest.approx(1.6 * _COP)
    assert got.legionella_expected_source == "learned"
    assert base.legionella_expected_source == "default"
    assert got.legionella_by_step is None
    assert not got.element_steps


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
    assert inp.legionella_by_step is None  # no forced heat-up to 60 C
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
    assert all(sp <= limit and sp <= 60.0 for sp in setpoints)


def test_t_max_below_60_still_plans_and_forces_no_legionella_bound() -> None:
    """A t_max of 55 C is valid: the boiler runs its own legionella cycle."""
    from custom_components.alpha_ems_manager.const import CONF_BOILER_T_MAX_C

    coord = _legionella_coord(_DUE_TOMORROW)
    options = {**SIGNAL, CONF_BOILER_T_MAX_C: 55.0}
    inp = r.boiler_from_options(coord, options, now=T0)
    assert inp is not None
    assert inp.t_max_c == 55.0
    assert inp.legionella_by_step is None
    assert not inp.element_steps
    assert r.boiler_planning_state(coord, options) == "active"


# --- planned_by_ems attribution (#4902) ---


def _run_cycle(tracker, t0, planned):
    """One recognised cycle: 45 min at 62 C with power, then 15 min at 50 C."""
    from datetime import timedelta as td

    for minute in range(0, 46, 5):
        tracker.observe(t0 + td(minutes=minute), 62.0, 2000.0, planned)
    closed = False
    for minute in range(50, 66, 5):
        closed = tracker.observe(t0 + td(minutes=minute), 50.0, 0.0, None)
    return closed


@pytest.mark.parametrize("planned", [True, False, None])
def test_tracker_records_attribution_of_cycle_start(planned) -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
        window_planned_by_ems,
    )

    tracker = LegionellaTracker()
    assert _run_cycle(tracker, datetime(2026, 12, 1, 3, tzinfo=UTC), planned)
    assert window_planned_by_ems(tracker.windows[-1]) is planned
    restored = LegionellaTracker.from_dict(tracker.to_dict())
    assert window_planned_by_ems(restored.windows[-1]) is planned


def test_attribution_is_taken_at_run_start_only() -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
        window_planned_by_ems,
    )

    tracker = LegionellaTracker()
    t0 = datetime(2026, 12, 1, 3, tzinfo=UTC)
    tracker.observe(t0, 62.0, 2000.0, True)
    for minute in range(5, 46, 5):
        tracker.observe(t0 + timedelta(minutes=minute), 62.0, 2000.0, False)
    for minute in range(50, 66, 5):
        tracker.observe(t0 + timedelta(minutes=minute), 50.0, 0.0)
    assert window_planned_by_ems(tracker.windows[-1]) is True


def test_legacy_windows_load_with_null_attribution() -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
        window_planned_by_ems,
    )

    legacy = {
        "last_cycle": "2026-12-01T03:00:00+00:00",
        "peak_c": 62.0,
        "windows": [
            {
                "start": "2026-12-01T03:00:00+00:00",
                "end": "2026-12-01T03:45:00+00:00",
                "peak_c": 62.0,
            },
            {
                "start": "2026-12-02T03:00:00+00:00",
                "end": "2026-12-02T03:45:00+00:00",
                "peak_c": 62.0,
                "planned_by_ems": "yes",
            },
        ],
    }
    tracker = LegionellaTracker.from_dict(legacy)
    assert [window_planned_by_ems(w) for w in tracker.windows] == [None, None]
    assert "planned_by_ems" not in tracker.windows[0]
    assert (
        "planned_by_ems"
        not in LegionellaTracker.from_dict(tracker.to_dict()).windows[0]
    )


def test_report_carries_attribution_per_cycle(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    tracker = LegionellaTracker()
    _run_cycle(tracker, datetime(2026, 12, 1, 3, tzinfo=UTC), False)
    _run_cycle(tracker, datetime(2026, 12, 8, 3, tzinfo=UTC), True)
    _run_cycle(tracker, datetime(2026, 12, 15, 3, tzinfo=UTC), None)
    monkeypatch.setattr(r, "_boiler_build", lambda *a, **k: ("off", None))
    coord = SimpleNamespace(legionella_tracker=tracker)
    report = r.boiler_legionella_report(coord, {}, datetime(2026, 12, 16, tzinfo=UTC))
    assert [c["planned_by_ems"] for c in report["cycles"]] == [False, True, None]
    assert report["planned_by_ems"] is None
    _run_cycle(tracker, datetime(2026, 12, 22, 3, tzinfo=UTC), True)
    report = r.boiler_legionella_report(coord, {}, datetime(2026, 12, 23, tzinfo=UTC))
    assert report["planned_by_ems"] is True


def test_feed_attributes_from_plan_at_run_start(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )
    from custom_components.alpha_ems_manager.ems_runtime import legionella as lg

    tracker = LegionellaTracker()
    coord = SimpleNamespace(legionella_tracker=tracker, runtime_store=None)
    temps = iter([62.0] * 10 + [50.0] * 4)
    monkeypatch.setattr(lg, "_temperature", lambda *a, **k: next(temps))
    monkeypatch.setattr(lg, "ev_options", lambda c: {})
    monkeypatch.setattr(lg, "read_role_w", lambda *a: 2000.0)
    coord._role_entities = {"boiler": ["x"]}
    coord.hass = None
    monkeypatch.setattr(lg, "plan_holds_legionella", lambda c, n: True)
    t0 = datetime(2026, 12, 1, 3, tzinfo=UTC)
    for i in range(14):
        lg.feed_legionella(coord, t0 + timedelta(minutes=5 * i))
    assert tracker.windows[-1]["planned_by_ems"] is True


def test_plan_holds_legionella_none_without_plan(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )
    from custom_components.alpha_ems_manager.ems_runtime import legionella as lg

    coord = SimpleNamespace(legionella_tracker=LegionellaTracker())
    monkeypatch.setattr(lg, "ev_options", lambda c: {})
    now = datetime(2026, 12, 1, 3, tzinfo=UTC)
    monkeypatch.setattr(lg, "_boiler_build", lambda *a, **k: ("off", None))
    assert lg.plan_holds_legionella(coord, now) is None
    monkeypatch.setattr(lg, "_boiler_build", lambda *a, **k: ("active", object()))
    monkeypatch.setattr(lg, "_legionella_due_steps", lambda *a: range(0))
    assert lg.plan_holds_legionella(coord, now) is False
    monkeypatch.setattr(lg, "_legionella_due_steps", lambda *a: range(4, 8))
    assert lg.plan_holds_legionella(coord, now) is True


# --- learned run thresholds (defaults equal the old 60/61 C constants) ---


def _series(tracker, t0, peak, comfort=False):
    """45 min at ``peak`` with power, then 15 min cold; True when a run closed."""
    from datetime import timedelta as td

    for minute in range(0, 46, 5):
        tracker.observe(t0 + td(minutes=minute), peak, 2000.0, None)
    closed = False
    for minute in range(50, 66, 5):
        closed = tracker.observe(t0 + td(minutes=minute), 45.0, 0.0, None)
    return closed


def _history_tracker(peaks):
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    tracker = LegionellaTracker()
    for i, peak in enumerate(peaks):
        assert _series(tracker, datetime(2026, 11, 1 + i * 7, 3, tzinfo=UTC), peak)
    return tracker


def test_default_tracker_keeps_old_behaviour_and_state_shape() -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    tracker = LegionellaTracker()
    assert not _series(tracker, datetime(2026, 12, 1, 3, tzinfo=UTC), 60.9)
    assert _series(tracker, datetime(2026, 12, 2, 3, tzinfo=UTC), 61.0)
    assert set(tracker.to_dict()) == {"last_cycle", "peak_c", "windows"}
    assert not _series(tracker, datetime(2026, 12, 3, 3, tzinfo=UTC), 60.0)


def test_old_stored_state_loads_unchanged() -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    old = _history_tracker([62.0]).to_dict()
    loaded = LegionellaTracker.from_dict(old)
    assert (loaded.min_c, loaded.min_peak_c) == (None, None)
    assert loaded.to_dict() == old


def test_learned_lower_peak_is_recognised_comfort_heatup_is_not() -> None:
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )
    from custom_components.alpha_ems_manager.ems_runtime.legionella import (
        apply_learned_thresholds,
    )

    tracker = _history_tracker([61.5, 61.5, 61.5])
    apply_learned_thresholds(tracker)
    assert (tracker.min_c, tracker.min_peak_c) == (58.5, 59.5)
    assert _series(tracker, datetime(2026, 12, 20, 3, tzinfo=UTC), 60.0)  # < 61
    assert not _series(tracker, datetime(2026, 12, 21, 3, tzinfo=UTC), 55.0)
    assert not _series(tracker, datetime(2026, 12, 22, 3, tzinfo=UTC), 58.0)
    restored = LegionellaTracker.from_dict(tracker.to_dict())
    assert (restored.min_c, restored.min_peak_c) == (58.5, 59.5)


def test_derivation_needs_history_and_is_clamped() -> None:
    from custom_components.alpha_ems_manager.ems_runtime.legionella import (
        derive_thresholds,
    )

    def w(*peaks):
        return [{"peak_c": p} for p in peaks]

    assert derive_thresholds(w(65, 65)) is None
    assert derive_thresholds([]) is None
    assert derive_thresholds(w(70, 70, 70)) == (60.0, 61.0)  # never above defaults
    assert derive_thresholds(w(58, 58, 58)) == (57.0, 58.0)  # floor
    assert derive_thresholds(w(65, "x", None, 65, 65)) == (60.0, 61.0)
