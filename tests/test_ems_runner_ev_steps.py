from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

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
