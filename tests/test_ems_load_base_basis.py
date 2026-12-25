"""Base-load training basis, flexible add-back and basis reset (synthetic data)."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_history import (
    add_back_flexible,
    base_quarter_kwh,
    ensure_load_basis,
    flex_roles,
    history_from_days,
    load_basis,
    role_quarter_means,
)
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_ems_load_wiring import _coord, _run, _trained_state
from tests.test_ems_shadow_runner import NOW, _view

TZ = ZoneInfo("Europe/Amsterdam")
D0 = date(2027, 1, 1)


def _day(
    day: date = D0,
    *,
    measured=1.0,
    ev=None,
    ev_expected=False,
    roles=None,
    count=96,
) -> DayRecord:
    record = DayRecord(day=day, tz_key=str(TZ), interval_count=96)
    for i in range(count):
        record.record_interval(
            i,
            measured_kwh=measured,
            ev_kwh=ev,
            ev_expected=ev_expected,
            role_kwh=roles,
        )
    return record


def _values(history):
    return [v for _, v in history]


def test_no_roles_equals_the_existing_history_exactly() -> None:
    days = [_day(ev=0.2, ev_expected=True), _day(D0 + timedelta(days=1))]
    before = D0 + timedelta(days=5)
    legacy = [
        (record_start, record.baseline_at(i))
        for record in days
        for i in range(record.interval_count)
        for record_start in [history_from_days([record], before, TZ)[i][0]]
    ]
    assert history_from_days(days, before, TZ) == legacy
    assert history_from_days(days, before, TZ, flex_roles({})) == legacy


def test_base_is_total_minus_airco_and_boiler_clamped_at_zero() -> None:
    record = _day(roles={"airco": 0.3, "boiler": 0.2})
    out = history_from_days([record], D0 + timedelta(days=1), TZ, {"airco", "boiler"})
    assert _values(out) == pytest.approx([0.5] * 96)
    big = _day(roles={"airco": 0.9, "boiler": 0.9})
    out = history_from_days([big], D0 + timedelta(days=1), TZ, {"airco", "boiler"})
    assert _values(out) == [0.0] * 96


def test_ev_is_subtracted_exactly_once() -> None:
    # EV expected and read: baseline_at already took it out; roles come on top.
    record = _day(ev=0.4, ev_expected=True, roles={"airco": 0.1})
    out = history_from_days([record], D0 + timedelta(days=1), TZ, {"airco"})
    assert _values(out) == pytest.approx([1.0 - 0.4 - 0.1] * 96)
    # EV expected but unread: the quarter is skipped, as baseline_at does.
    record = _day(ev=None, ev_expected=True, roles={"airco": 0.1})
    assert history_from_days([record], D0 + timedelta(days=1), TZ, {"airco"}) == []


def test_a_missing_role_sample_skips_the_quarter() -> None:
    record = _day(roles={"airco": 0.1})
    record.role_kwh["airco"][10] = None
    out = history_from_days([record], D0 + timedelta(days=1), TZ, {"airco"})
    assert len(out) == 95
    # A classified role with no series at all skips every quarter.
    plain = _day()
    assert history_from_days([plain], D0 + timedelta(days=1), TZ, {"boiler"}) == []


def test_add_back_follows_the_modelled_set() -> None:
    base = [1.0, 1.0, 1.0]
    means = {"airco": [0.1, 0.2, 0.3], "boiler": [0.5, 0.5, 0.5]}
    both = add_back_flexible(base, means, frozenset())
    assert both == pytest.approx([1.6, 1.7, 1.8])
    only_boiler = add_back_flexible(base, means, frozenset({"airco"}))
    assert only_boiler == pytest.approx([1.5, 1.5, 1.5])
    assert add_back_flexible(base, means, frozenset({"airco", "boiler"})) == base
    assert all(a >= b for a, b in zip(both, base, strict=True))


def test_role_quarter_means_use_the_last_14_days_and_ignore_none() -> None:
    days = [
        _day(D0 + timedelta(days=n), roles={"airco": 10.0 if n < 3 else 1.0})
        for n in range(17)
    ]
    days[16].role_kwh["airco"][5] = None
    means = role_quarter_means(days, "airco")
    assert len(means) == 96
    assert means[0] == pytest.approx(1.0)  # only the last 14 days: all 1.0
    assert means[5] == pytest.approx(1.0)  # the None sample is ignored
    assert role_quarter_means([_day()], "airco") == [0.0] * 96


def test_ensure_load_basis_resets_only_on_a_change() -> None:
    state = LearnedState(load={"count": [3]}, extra={"keep": 1})
    same = ensure_load_basis(state, "total")
    assert same == state
    changed = ensure_load_basis(state, load_basis({"boiler", "airco"}))
    assert changed.load == {}
    assert changed.extra == {"keep": 1, "load_basis": "base:airco,boiler"}
    assert state.load == {"count": [3]}  # the input is not mutated
    assert ensure_load_basis(changed, "base:airco,boiler") == changed
    back = ensure_load_basis(changed, "total")
    assert back.load == {} and back.extra["load_basis"] == "total"


def test_ensure_load_basis_drops_the_trend_day_only_on_a_change() -> None:
    state = LearnedState(
        load={"count": [3]},
        extra={"keep": 1, "load_trend_day": {"day": "2026-03-02"}},
    )
    assert ensure_load_basis(state, "total") == state  # same basis keeps it
    changed = ensure_load_basis(state, load_basis({"airco"}))
    assert "load_trend_day" not in changed.extra
    assert changed.extra == {"keep": 1, "load_basis": "base:airco"}
    assert state.extra["load_trend_day"] == {"day": "2026-03-02"}


def _teach(coord, flex_options, role_kwh, ev_kwh=None, ev_expected=False):
    coord.entry = SimpleNamespace(data={}, options=flex_options)
    result = SimpleNamespace(start_utc=NOW, energy_kwh=1.0)
    coord._ems_issued_load = {NOW: 0.8}
    learned_mod.teach_load(coord, result, ev_kwh, ev_expected, TZ, role_kwh)


def test_teach_load_trains_on_base_and_resets_on_a_basis_change() -> None:
    coord = _coord(_trained_state())
    before = coord.ems_learned.load
    roles = {CONF_DEVICE_ROLES: {"sensor.a": "airco"}}
    _teach(coord, roles, {"airco": 0.4})
    assert coord.ems_learned.extra["load_basis"] == "base:airco"
    # The old (total-basis) bias was dropped, one fresh base sample was learned.
    assert coord.ems_learned.load != before
    assert max(coord.ems_learned.load["count"]) == 1
    # A missing role sample teaches nothing.
    count = coord.ems_learned.load
    _teach(coord, roles, {"airco": None})
    assert coord.ems_learned.load == count


def test_teach_load_without_roles_is_unchanged() -> None:
    coord = _coord(_trained_state())
    before = coord.ems_learned
    _teach(coord, {}, None)
    assert "load_basis" not in coord.ems_learned.extra
    assert max(coord.ems_learned.load["count"]) == max(before.load["count"]) + 1


def _snap_load(coord, view):
    return _run(coord, view).load_forecast.p50


def _role_days(roles):
    return [_day(D0 + timedelta(days=n), roles=roles) for n in range(3)]


def test_runner_adds_the_flexible_roles_back_to_the_learned_series() -> None:
    from tests.test_ems_shadow_runner import _view

    view = _view()
    plain = _coord(_trained_state())
    base = _snap_load(plain, view)

    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(
        data={}, options={CONF_DEVICE_ROLES: {"a": "airco", "b": "boiler"}}
    )
    coord.store.learned_days.return_value = _role_days({"airco": 0.05, "boiler": 0.1})
    lifted = _snap_load(coord, view)
    assert lifted == pytest.approx([v + 0.15 for v in base])
    assert all(a >= b for a, b in zip(lifted, base, strict=True))


def test_runner_never_adds_a_modelled_role_twice(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import ems_runner
    from tests.test_ems_shadow_runner import _view

    view = _view()
    base = _snap_load(_coord(_trained_state()), view)
    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(
        data={}, options={CONF_DEVICE_ROLES: {"a": "airco", "b": "boiler"}}
    )
    coord.store.learned_days.return_value = _role_days({"airco": 0.05, "boiler": 0.1})
    monkeypatch.setattr(ems_runner, "_modelled_roles", lambda *_: frozenset({"airco"}))
    assert _snap_load(coord, view) == pytest.approx([v + 0.1 for v in base])


def test_without_roles_the_runner_load_is_unchanged() -> None:
    from tests.test_ems_shadow_runner import _view

    view = _view()
    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(data={}, options={})
    coord.store.learned_days.return_value = _role_days({"airco": 0.5})
    assert _snap_load(coord, view) == _snap_load(_coord(_trained_state()), view)


def test_ems_store_load_state_is_untouched() -> None:
    import inspect

    from custom_components.alpha_ems_manager import ems_store

    assert "load_basis" not in inspect.getsource(ems_store)


def test_runner_selector_matches_modelled_roles(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.forecast import signature_roles

    seen = []
    real = signature_roles.select_load_models

    def spy(modelled, airco, base, total):
        choice = real(modelled, airco, base, total)
        seen.append((modelled, choice))
        return choice

    monkeypatch.setattr(ems_runner, "select_load_models", spy)
    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(
        data={}, options={CONF_DEVICE_ROLES: {"sensor.ac": "airco"}}
    )
    coord.ems_learned = LearnedState(
        load=_trained_state(),
        thermal={"airco": {"status": "learned"}, "base": {"status": "learned"}},
    )
    monkeypatch.setattr(
        ems_runner, "_modelled_roles", lambda c, o: frozenset({"airco"})
    )
    sources: dict[str, str] = {}
    ems_runner.snapshot_from_refresh(coord, NOW, _view(), sources)
    assert seen, "the selector was not used"
    modelled, choice = seen[-1]
    assert modelled == frozenset({"airco"})
    assert choice.variant == "airco_base"
    assert sources["load"] == "learned"


def test_a_missing_sensor_gives_none_not_zero() -> None:
    assert base_quarter_kwh(None, None, False, None, ()) is None
    assert base_quarter_kwh(1.0, None, True, None, ()) is None
    assert base_quarter_kwh(1.0, None, False, {"boiler": None}, {"boiler"}) is None
    assert base_quarter_kwh(1.0, None, False, {}, {"boiler"}) is None


def test_roles_are_subtracted_and_clamped_at_zero() -> None:
    roles = {"boiler": 0.3, "airco": 0.2}
    assert base_quarter_kwh(1.0, 0.1, True, roles, {"boiler", "airco"}) == (
        pytest.approx(0.4)
    )
    assert base_quarter_kwh(0.2, None, False, roles, {"boiler"}) == 0.0


def test_baseline_at_and_base_quarter_kwh_share_one_derivation() -> None:
    from custom_components.alpha_ems_manager.ems.energy import load_flow

    assert (
        base_quarter_kwh.__globals__["quarter_base_kwh"] is load_flow.quarter_base_kwh
    )
    assert DayRecord.baseline_at.__globals__["quarter_base_kwh"] is (
        load_flow.quarter_base_kwh
    )
    record = _day(measured=1.0, ev=0.25, ev_expected=True)
    assert record.baseline_at(0) == base_quarter_kwh(1.0, 0.25, True, None, ())


def test_weather_base_profile_leaves_the_load_basis_alone() -> None:
    """Heating subtraction is a read-time change: the stored basis stays valid."""
    from custom_components.alpha_ems_manager import ems_runner

    state = LearnedState(
        load={"count": [3]},
        extra={"load_basis": load_basis({"airco"}), "load_trend_day": {"day": "x"}},
    )
    coord = SimpleNamespace(
        store=SimpleNamespace(learned_days=lambda before=None: [_day()]),
        storage_marker=None,
        ems_learned=state,
    )
    view = SimpleNamespace(today=D0 + timedelta(days=1), tz=TZ)
    ems_runner._base_profile(coord, view, frozenset({"airco"}), None, 0.5)
    assert ensure_load_basis(state, load_basis({"airco"})) is state
    assert state.load == {"count": [3]}


# --- temperature- and day-type-aware add-back (#3489) -----------------------

SLOTS = list(range(96))


def _profile_days(n, role, value, start=D0):
    """``n`` days from ``start``; ``value(day)`` is the per-quarter kWh."""
    return [
        _day(start + timedelta(days=i), roles={role: value(start + timedelta(days=i))})
        for i in range(n)
    ]


def _steps(day):
    return [day] * 96, SLOTS


def test_boiler_add_back_reproduces_weekday_and_weekend() -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    days = _profile_days(28, "boiler", lambda d: 0.5 if d.weekday() >= 5 else 0.1)
    saturday = next(
        D0 + timedelta(days=i)
        for i in range(28, 40)
        if (D0 + timedelta(days=i)).weekday() == 5
    )
    monday = saturday + timedelta(days=2)
    weekend = profiled_role_means(days, "boiler", *_steps(saturday))
    weekday = profiled_role_means(days, "boiler", *_steps(monday))
    flat = role_quarter_means(days, "boiler")
    assert weekend == pytest.approx([0.5] * 96)
    assert weekday == pytest.approx([0.1] * 96)
    # weekend MAE against the true 0.5 is lower than with the flat mean
    assert sum(abs(v - 0.5) for v in weekend) < sum(abs(v - 0.5) for v in flat)


def test_boiler_profile_skips_legionella_days() -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    spike = {
        D0 + timedelta(days=i)
        for i in range(28)
        if (D0 + timedelta(days=i)).weekday() == 1
    }
    days = _profile_days(28, "boiler", lambda d: 5.0 if d in spike else 0.1)
    tuesday = max(spike) + timedelta(days=7)
    got = profiled_role_means(days, "boiler", *_steps(tuesday), skip_days=spike)
    assert got == pytest.approx([0.1] * 96)


def test_boiler_one_weekend_day_falls_back_to_flat() -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    # Start on a Monday outside any Dutch public holiday: since #4057 a holiday
    # counts as a weekend day, and 2027-01-01 would add a second weekend day.
    start = date(2027, 1, 4)
    days = _profile_days(
        14, "boiler", lambda d: 0.5 if d.weekday() >= 5 else 0.1, start=start
    )
    weekend = [d.day for d in days if d.day.weekday() >= 5]
    skip = set(weekend[:-1])  # one weekend day left in the window
    saturday = D0 + timedelta(days=60)
    saturday += timedelta(days=(5 - saturday.weekday()) % 7)
    got = profiled_role_means(days, "boiler", *_steps(saturday), skip_days=skip)
    assert got == pytest.approx(role_quarter_means(days, "boiler"))


def _airco_days(n=14):
    return _profile_days(n, "airco", lambda d: 0.2)


def test_airco_cold_day_is_higher_than_mild_within_clamp() -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    days = _airco_days()
    temps = {d.day: 10.0 for d in days}
    cold, mild = D0 + timedelta(days=20), D0 + timedelta(days=21)
    kw = {"day_temps": temps, "forecast_temps": {cold: 0.0, mild: 16.0}}
    flat = role_quarter_means(days, "airco")
    day_kwh = sum(flat)  # 19.2 kWh/day learned at 10 C (deficit 6 K)
    c = profiled_role_means(days, "airco", [cold] * 96, SLOTS, slope=1.0, **kw)
    m = profiled_role_means(days, "airco", [mild] * 96, SLOTS, slope=1.0, **kw)
    assert c[0] / flat[0] == pytest.approx((day_kwh + 10.0) / day_kwh)
    assert m[0] / flat[0] == pytest.approx((day_kwh - 6.0) / day_kwh)
    assert c[0] > flat[0] > m[0]
    # a steep slope hits both ends of the 0.5 - 2.0 clamp
    c2 = profiled_role_means(days, "airco", [cold] * 96, SLOTS, slope=2.0, **kw)
    m2 = profiled_role_means(days, "airco", [mild] * 96, SLOTS, slope=2.0, **kw)
    assert c2[0] / flat[0] == pytest.approx(2.0)
    assert m2[0] / flat[0] == pytest.approx(0.5)


@pytest.mark.parametrize("n", [13, 5])
def test_short_history_equals_the_flat_mean(n) -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    days = _airco_days(n)
    day = D0 + timedelta(days=30)
    got = profiled_role_means(
        days,
        "airco",
        *_steps(day),
        day_temps={d.day: 10.0 for d in days},
        forecast_temps={day: -5.0},
        slope=1.0,
    )
    assert got == role_quarter_means(days, "airco")
    boiler = _profile_days(n, "boiler", lambda d: 0.5 if d.weekday() >= 5 else 0.1)
    assert profiled_role_means(boiler, "boiler", *_steps(day)) == role_quarter_means(
        boiler, "boiler"
    )


def test_airco_without_temperature_or_slope_is_flat() -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    days = _airco_days()
    day = D0 + timedelta(days=30)
    flat = role_quarter_means(days, "airco")
    temps = {d.day: 10.0 for d in days}
    assert profiled_role_means(days, "airco", *_steps(day)) == flat
    assert (
        profiled_role_means(
            days, "airco", *_steps(day), day_temps=temps, forecast_temps={}, slope=1.0
        )
        == flat
    )
    assert (
        profiled_role_means(
            days,
            "airco",
            *_steps(day),
            day_temps=temps,
            forecast_temps={day: 0.0},
            slope=0.0,
        )
        == flat
    )


def test_modelled_role_is_never_added_back_with_profiles() -> None:
    from custom_components.alpha_ems_manager.ems_history import profiled_role_means

    days = _airco_days() + _profile_days(14, "boiler", lambda d: 0.3)
    day = D0 + timedelta(days=30)
    means = {r: profiled_role_means(days, r, *_steps(day)) for r in ("airco", "boiler")}
    out = add_back_flexible([0.0] * 96, means, frozenset({"airco", "boiler"}))
    assert out == [0.0] * 96


def test_previous_state_loads_unchanged_and_basis_wipes_nothing() -> None:
    state = LearnedState(load={"count": [3]}, extra={"keep": 1})
    assert ensure_load_basis(state, "total") is state
    assert ensure_load_basis(state, load_basis({"airco", "boiler"})) is not state
    assert (
        ensure_load_basis(
            ensure_load_basis(state, load_basis({"airco"})), load_basis({"airco"})
        ).load
        == {}
    )


def test_runner_boiler_add_back_follows_the_day_type() -> None:
    view = _view()
    base = _snap_load(_coord(_trained_state()), view)
    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(data={}, options={CONF_DEVICE_ROLES: {"b": "boiler"}})
    start = D0 - timedelta(days=10)
    coord.store.learned_days.return_value = [
        _day(
            start + timedelta(days=n),
            roles={
                "boiler": 0.5 if (start + timedelta(days=n)).weekday() >= 5 else 0.1
            },
        )
        for n in range(28)
    ]
    lifted = _snap_load(coord, view)
    # NOW is a Tuesday, the series covers Tue-Wed: weekday level, not flat
    assert lifted == pytest.approx([v + 0.1 for v in base])
