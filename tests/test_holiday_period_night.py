# ruff: noqa: F811
"""Night comparison for option ``holiday_period_day_type`` (#5297).

Mode: off by default. Three runs (option absent, stored default False, on) are
compared on a synthetic night fixture: the executed battery rows and reserve
writes of the real coordinator step, and the legacy load profile
(``_base_profile``) that feeds the LP. Off equals absent bit for bit; on moves
only the profile of the year-end period days.
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_HOLIDAY_PERIOD_DAY_TYPE,
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    DEFAULT_HOLIDAY_PERIOD_DAY_TYPE,
    DOMAIN,
    SLOTS_PER_DAY,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig

from .ems.integration.conftest import requires_solver
from .synthetic import TZ, flat_day
from .test_hold_not_executed import (  # noqa: F401  (env is a pytest fixture)
    START,
    _fresh_writer,
    _plain_rows,
    _step,
    env,
)


def _config_for(options: dict, base):
    from dataclasses import replace

    cfg = SourceConfig.from_entry(
        MockConfigEntry(domain=DOMAIN, data={}, options=options)
    )
    return replace(base, holiday_period_day_type=cfg.holiday_period_day_type)


def test_option_defaults_to_off_in_the_config() -> None:
    assert DEFAULT_HOLIDAY_PERIOD_DAY_TYPE is False
    absent = SourceConfig.from_entry(
        MockConfigEntry(domain=DOMAIN, data={}, options={})
    )
    assert absent.holiday_period_day_type is False
    on = SourceConfig.from_entry(
        MockConfigEntry(
            domain=DOMAIN, data={}, options={CONF_HOLIDAY_PERIOD_DAY_TYPE: True}
        )
    )
    assert on.holiday_period_day_type is True


def test_coordinator_refresh_passes_the_switch_to_every_forecast_call() -> None:
    source = inspect.getsource(
        coordinator_module.AlphaEmsCoordinator._async_update_data
    )
    assert "holiday_period = bool(self.config.holiday_period_day_type)" in source
    assert "records, today, subtract_roles, holiday_period" in source
    assert "records, today, today, tz, inputs, holiday_period" in source
    assert "records, today, tomorrow, tz, inputs, holiday_period" in source


async def _night_run(env, options: dict) -> dict:
    coord = env.coord
    coord.config = _config_for(options, coord.config)
    coord.decision_explanation = SimpleNamespace(benefit_eur=1.0)
    coord.holding_benefit = {"benefit_eur": 1.35, "basis": "hold_run"}
    _fresh_writer(env, financial_today=0)
    env.writes.clear()
    await _step(env, START)
    rows = [
        (r["start"], r["action"], r.get("battery_kw"), r.get("reason"))
        for r in sensor_module._lp_series(coord)
    ]
    return {
        "rows": rows,
        "plain": _plain_rows(env),
        "writes": list(env.writes),
    }


@requires_solver
async def test_night_default_equals_option_absent_and_on(env) -> None:
    base = {CONF_PROBE_HUB: "hub", CONF_MANAGED_BACKUP_RESERVE: True}
    absent = await _night_run(env, dict(base))
    default = await _night_run(
        env, {**base, CONF_HOLIDAY_PERIOD_DAY_TYPE: DEFAULT_HOLIDAY_PERIOD_DAY_TYPE}
    )
    on = await _night_run(env, {**base, CONF_HOLIDAY_PERIOD_DAY_TYPE: True})
    assert absent["writes"], "the night fixture writes the reserve"
    assert any(r[1] == "hold" for r in absent["rows"])
    assert absent == default
    # 5 January is outside the year-end period: the executed plan is the same.
    assert on == absent


def _profile(records, today: date, target: date, on: bool | None):
    config = SimpleNamespace()
    if on is not None:
        config.holiday_period_day_type = on
    coordinator = SimpleNamespace(config=config)
    view = SimpleNamespace(today=today)
    return ems_runner._base_profile(coordinator, view, frozenset(), target)


@pytest.fixture
def history_fx(monkeypatch):
    today = date(2026, 12, 30)
    records = [flat_day(today - timedelta(days=o), 24.0, tz=TZ) for o in range(7, 36)]
    # Period days already past: 24-27 Dec at 15 kWh.
    records += [flat_day(date(2026, 12, d), 15.0, tz=TZ) for d in range(24, 28)]
    monkeypatch.setattr(
        ems_runner, "learned_days", lambda coordinator, before=None: list(records)
    )
    return today, records


def test_legacy_load_profile_off_is_bit_identical_to_absent(history_fx) -> None:
    today, records = history_fx
    for target in (date(2026, 12, 31), date(2027, 1, 4)):
        absent = _profile(records, today, target, None)
        off = _profile(records, today, target, False)
        assert absent.tobytes() == off.tobytes()


def test_legacy_load_profile_on_moves_only_the_period_days(history_fx) -> None:
    today, records = history_fx
    ordinary = date(2027, 1, 4)
    off_ord = _profile(records, today, ordinary, False)
    on_ord = _profile(records, today, ordinary, True)
    assert off_ord.shape == (SLOTS_PER_DAY,)
    # With the option on the period days no longer pollute ordinary history.
    assert off_ord.sum() < on_ord.sum()
    period = date(2026, 12, 31)
    off_p = _profile(records, today, period, False)
    on_p = _profile(records, today, period, True)
    assert on_p.sum() < off_p.sum()
    assert on_p.sum() == pytest.approx(15.0, rel=0.05)
