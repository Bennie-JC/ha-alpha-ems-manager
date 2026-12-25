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
