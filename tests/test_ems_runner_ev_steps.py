from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.insight.ev_metrics import EvWeek

T0 = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
CHARGER = EvCharger(
    steps=4,
    plugged_in=True,
    departure_step=4,
    required_kwh=2.0,
    power_min_kw=1.4,
    power_max_kw=4.0,
)


def _inputs():
    problem = SimpleNamespace(
        step_h=0.25,
        steps=4,
        import_price=[0.3, 0.1, 0.2, 0.1],
        load_kwh=[0.0, 0.0, 0.0, 0.0],
        pv_kwh=[0.0, 0.5, 0.25, 0.0],
    )
    return SimpleNamespace(problem=problem)


def test_ev_week_none_without_charger():
    assert ems_runner.ShadowRunner().ev_week() is None


def test_record_builds_week_and_replaces_overlap():
    runner = ems_runner.ShadowRunner()
    runner._ev_spec = CHARGER
    plan = SimpleNamespace(loads={"ev": [0.0, 4.0, 4.0, 0.0]})
    runner._record_ev_week(_inputs(), plan, T0)
    week = runner.ev_week()
    assert isinstance(week, EvWeek)
    assert week.delivered_kwh == 2.0
    assert week.pv_kwh == 0.75
    runner._record_ev_week(
        _inputs(),
        SimpleNamespace(loads={"ev": [0.0, 0.0, 0.0, 0.0]}),
        T0 + timedelta(minutes=15),
    )
    assert len(runner.ev_steps) == 5
    assert runner.ev_steps[0].start == T0


def test_no_spec_clears_charger():
    runner = ems_runner.ShadowRunner()
    runner._ev_spec = CHARGER
    runner._record_ev_week(_inputs(), SimpleNamespace(loads={"ev": [4.0] * 4}), T0)
    runner._ev_spec = None
    runner._record_ev_week(_inputs(), SimpleNamespace(loads={}), T0)
    assert runner.ev_week() is None


def _patched_runner(monkeypatch, state):
    """A runner whose EV inputs build a charger; ``state`` is the outage state."""
    monkeypatch.setattr(
        ems_runner, "ev_options", lambda c: {"ev_control_stage": "live"}
    )
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: None)
    monkeypatch.setattr(ems_runner, "import_limit_kw", lambda o: None)
    monkeypatch.setattr(ems_runner, "_soc_fraction", lambda o, s: (None, None))
    monkeypatch.setattr(
        ems_runner,
        "ev_spec_from_state",
        lambda *a, **k: SimpleNamespace(
            spec=CHARGER,
            reason=None,
            source="soc",
            power_cap_source=None,
            power_cap_w=None,
            window_source="none",
            need_kwh_per_pct=None,
            target_source=None,
        ),
    )
    data = None if state is None else {"outage": {"state": state}}
    return ems_runner.ShadowRunner(), SimpleNamespace(data=data)


def _with_ev(runner, coordinator):

    @dataclass(frozen=True)
    class P:
        steps: int = 4
        step_h: float = 0.25
        loads: tuple = ()
        max_import_kw: float | None = None
        discharge_house_only_steps: tuple | None = None

    @dataclass(frozen=True)
    class Inp:
        problem: P
        fallback_problem: object = None

    return runner._with_ev(coordinator, T0, Inp(P()))


@pytest.mark.parametrize(
    "state", ["suspected", "partial", "confirmed", "recovering", "flickering", "x"]
)
def test_outage_blocks_ev_load_and_intent(monkeypatch, state):
    runner, coordinator = _patched_runner(monkeypatch, state)
    result = _with_ev(runner, coordinator)
    assert result.problem.loads == ()
    assert runner._ev_spec is None
    assert runner.ev_reason == "outage"
    shadow = runner._ev_device_plan(T0, SimpleNamespace(plan=None))
    assert shadow.intent.on is False
    assert shadow.reason_off == "outage"


@pytest.mark.parametrize("state", [None, "normal"])
def test_normal_or_unconfigured_keeps_ev_load(monkeypatch, state):
    runner, coordinator = _patched_runner(monkeypatch, state)
    result = _with_ev(runner, coordinator)
    assert result.problem.loads == (CHARGER,)
    assert runner._ev_spec is CHARGER


def test_ev_resumes_when_state_returns_to_normal(monkeypatch):
    runner, coordinator = _patched_runner(monkeypatch, "confirmed")
    assert _with_ev(runner, coordinator).problem.loads == ()
    coordinator.data = {"outage": {"state": "normal"}}
    assert _with_ev(runner, coordinator).problem.loads == (CHARGER,)
    assert runner.ev_reason is None


def test_malformed_outage_data_is_unconfigured(monkeypatch):
    runner, coordinator = _patched_runner(monkeypatch, None)
    coordinator.data = {"outage": "oops"}
    assert _with_ev(runner, coordinator).problem.loads == (CHARGER,)


# --- frozen car SoC: estimate as plan input (#4170) -------------------------

_RUN = T0 - timedelta(minutes=17)
_EST_OPTS = {
    "ev_soc_entity": "sensor.soc",
    "ev_battery_kwh": 60,
    "ev_charge_efficiency": 1.0,
}


def _soc_state(**kw):
    from custom_components.alpha_ems_manager.ems.planner.ev_inputs import EvState

    base = {
        "connected": True,
        "soc": 65.0,
        "soc_health": "ok",
        "soc_age_min": 300.0,
        "soc_changed_at": _RUN - timedelta(hours=5),
        "charging_now": True,
        "running_since": _RUN,
        "energy_kwh": 3.0,
        "energy_health": "ok",
        "energy_changed_at": _RUN + timedelta(minutes=1),
        "delivered_kwh": 2.0,
    }
    return EvState(**{**base, **kw})


def _est(runner, state):
    return runner._with_soc_estimate(state, _EST_OPTS, T0)


def test_frozen_soc_gives_estimate_and_zero_delivered():
    out = _est(ems_runner.ShadowRunner(), _soc_state())
    assert out.soc_estimated_pct == pytest.approx(65.0 + 3.0 / 0.6)
    assert out.soc_reason == "ok"
    assert out.delivered_kwh == 0.0
    assert out.soc_age_min == 300.0


def test_stale_frozen_soc_is_estimated_from_the_raw_value():
    st = _soc_state(soc=None, soc_health="stale", soc_raw=65.0)
    out = _est(ems_runner.ShadowRunner(), st)
    assert out.soc_estimated_pct == pytest.approx(70.0)
    parked = _soc_state(soc=None, soc_health="stale", soc_raw=65.0, charging_now=False)
    assert _est(ems_runner.ShadowRunner(), parked).soc_estimated_pct is None


def test_unavailable_soc_is_not_estimated():
    st = _soc_state(soc=None, soc_health="implausible")
    assert _est(ems_runner.ShadowRunner(), st) is st


def test_estimated_need_equals_need_at_the_estimated_soc():
    from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
        ev_spec_from_state,
    )

    opts = {**_EST_OPTS, "ev_target_soc": 0.9, "ev_planning_enabled": True}
    out = _est(ems_runner.ShadowRunner(), _soc_state())
    base = _soc_state(soc=out.soc_estimated_pct, delivered_kwh=0.0)
    kw = {"steps": 8, "step_hours": 0.25}
    a = ev_spec_from_state(opts, out, T0, **kw)
    b = ev_spec_from_state(opts, base, T0, **kw)
    assert a.spec is not None and b.spec is not None
    assert a.spec.required_kwh == pytest.approx(b.spec.required_kwh)


@pytest.mark.parametrize(("offset_s", "expected"), [(-61, None), (-60, 3.0), (0, 3.0)])
def test_energy_counter_60_second_boundary(offset_s, expected):
    runner = ems_runner.ShadowRunner()
    st = _soc_state(energy_changed_at=_RUN + timedelta(seconds=offset_s))
    assert runner._session_energy_kwh(st) == expected
    assert runner._session_energy_kwh(_soc_state(energy_changed_at=None)) is None


def test_counter_drop_suppresses_until_a_new_running_since():
    runner = ems_runner.ShadowRunner()
    assert runner._session_energy_kwh(_soc_state(energy_kwh=3.0)) == 3.0
    # Within the tolerance: still counted.
    assert runner._session_energy_kwh(_soc_state(energy_kwh=2.6)) == 2.6
    # Reset: suppressed, also when the counter later grows again.
    assert runner._session_energy_kwh(_soc_state(energy_kwh=0.1)) is None
    assert runner._session_energy_kwh(_soc_state(energy_kwh=4.0)) is None
    new = _RUN + timedelta(minutes=30)
    st = _soc_state(
        running_since=new,
        energy_kwh=4.0,
        energy_changed_at=new + timedelta(seconds=5),
    )
    assert runner._session_energy_kwh(st) == 4.0


def test_restart_takes_the_first_reading_at_face_value():
    runner = ems_runner.ShadowRunner()
    assert runner._ev_energy_last is None
    assert runner._session_energy_kwh(_soc_state(energy_kwh=0.2)) == 0.2
    stopped = _soc_state(charging_now=False)
    assert runner._session_energy_kwh(stopped) is None
    assert runner._ev_energy_session is None


def test_with_ev_sets_source_and_reason(monkeypatch):
    runner, coordinator = _patched_runner(monkeypatch, None)
    coordinator.hass = None
    from custom_components.alpha_ems_manager.ems.planner import ev_inputs

    monkeypatch.setattr(ems_runner, "_soc_fraction", ev_inputs._soc_fraction)
    monkeypatch.setattr(
        ems_runner, "ev_options", lambda c: {**_EST_OPTS, "ev_planning_enabled": True}
    )
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: _soc_state())
    _with_ev(runner, coordinator)
    assert runner._ev_soc_source == "estimated_from_session"
    assert runner._ev_soc_reason == "ok"
    assert runner._ev_delivered_kwh == 0.0
    monkeypatch.setattr(
        ems_runner, "read_ev_state", lambda *a: _soc_state(running_since=None)
    )
    _with_ev(runner, coordinator)
    assert runner._ev_soc_source == "measured"


def test_with_ev_tolerates_spec_without_target_fields(monkeypatch):
    """A minimal spec object (no car_limit_pct / planned_target_pct) must not raise."""
    runner, coordinator = _patched_runner(monkeypatch, None)
    _with_ev(runner, coordinator)
    assert runner._ev_car_limit_pct is None
    assert runner._ev_planned_target_pct is None


@pytest.mark.parametrize(
    ("entity", "want"),
    [
        ("sensor.alphaess_today_s_energy_charge_battery", None),
        ("sensor.easee_session_energy", "sensor.easee_session_energy"),
    ],
)
def test_soc_energy_entity_skips_battery_counter(monkeypatch, entity, want):
    """#4270 site _with_ev: the diagnostics energy entity is never a battery counter."""
    runner, coordinator = _patched_runner(monkeypatch, None)
    coordinator.hass = SimpleNamespace()
    monkeypatch.setattr(
        ems_runner,
        "ev_options",
        lambda c: {"ev_control_stage": "live", "ev_energy_added_entity": entity},
    )
    _with_ev(runner, coordinator)
    assert runner._ev_soc_energy_entity == want
