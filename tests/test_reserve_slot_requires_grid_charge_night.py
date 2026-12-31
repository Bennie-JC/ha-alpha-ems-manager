"""The option reserve_slot_requires_grid_charge (off by default) changes nothing.

No behaviour reads the option yet. One synthetic night: the optimizer plan, a
writer replay and the financial slot count are equal with the option absent,
with the default and with an explicit False.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.backup_reserve import (
    BackupReserveWriter,
    _financial_plan_slots,
)
from custom_components.alpha_ems_manager.const import (
    CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE as CONF_KEY,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_RESERVE_SLOT_REQUIRES_GRID_CHARGE as DEFAULT_VALUE,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_backup_reserve_writer import Driver, FakeHub, _fin
from .test_investment_plan_unchanged import _night_problem


def _options(variant: str) -> dict:
    if variant == "default":
        return {CONF_KEY: DEFAULT_VALUE}
    if variant == "explicit_false":
        return {CONF_KEY: False}
    return {}


def _config(options: dict) -> SourceConfig:
    entry = SimpleNamespace(data={}, options=options)
    return SourceConfig.from_entry(entry)  # type: ignore[arg-type]


async def _night(options: dict) -> tuple:
    config = _config(options)
    plan = build_and_solve(_night_problem(0.0))
    hub = FakeHub()
    driver = Driver(BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0))
    for target in (60.0, 30.0, 70.0):
        driver.t += 3700.0
        await _fin(driver, 20.0, target)
    snap = driver.writer.snapshot()
    slots = [_financial_plan_slots(a, p) for a in (False, True) for p in (False, True)]
    return config, plan, list(hub.writes), snap["write_log_today"], slots


def test_option_defaults_off() -> None:
    assert DEFAULT_VALUE is False
    assert _config({}).reserve_slot_requires_grid_charge is False
    assert _config({CONF_KEY: True}).reserve_slot_requires_grid_charge is True


@pytest.mark.parametrize("variant", ["default", "explicit_false"])
async def test_night_plan_reserve_and_writes_equal_to_absent(variant: str) -> None:
    base_cfg, base, base_writes, base_log, base_slots = await _night(_options("absent"))
    cfg, plan, writes, log, slots = await _night(_options(variant))
    assert cfg == base_cfg
    assert float(base.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(plan.charge_ac_kwh, base.charge_ac_kwh)
    assert np.array_equal(plan.discharge_ac_kwh, base.discharge_ac_kwh)
    assert np.array_equal(plan.soc_kwh, base.soc_kwh)
    assert plan.emergency_floor_kwh == base.emergency_floor_kwh
    assert writes == base_writes and writes
    assert log == base_log
    assert slots == base_slots


# --- grid_charge_ahead (#5310) ------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from custom_components.alpha_ems_manager.ems.execution.financial_reserve_target import (  # noqa: E402
    charge_ahead,
    grid_charge_ahead,
)

_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def _row(minutes: int, battery: float, **extra) -> dict:
    return {
        "start": (_NOW + timedelta(minutes=minutes)).isoformat(),
        "battery_kw": battery,
        **extra,
    }


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"import_kw": 0.0, "house_load_kw": 1.0, "pv_kw": 4.0}, False),  # PV-fed
        (
            {"import_kw": 1.0, "house_load_kw": 2.0, "pv_kw": 1.0},
            False,
        ),  # import = load
        ({"import_kw": 4.0, "house_load_kw": 1.0, "pv_kw": 0.0}, True),  # grid-fed
        ({"import_kw": 4.0, "house_load_kw": 1.0}, True),  # missing pv: old rule
        ({"import_kw": float("nan"), "house_load_kw": 1.0, "pv_kw": 0.0}, True),
        ({}, True),
    ],
)
def test_ac1_grid_charge_ahead_row_kinds(extra: dict, expected: bool) -> None:
    rows = [_row(15, 3.0, **extra)]
    assert grid_charge_ahead(rows, _NOW, 3600.0) is expected


def test_ac1_horizon_rule_equals_charge_ahead() -> None:
    grid = {"import_kw": 4.0, "house_load_kw": 1.0, "pv_kw": 0.0}
    for minutes, horizon in ((60, 3600.0), (61, 3600.0), (0, 3600.0), (-15, 3600.0)):
        rows = [_row(minutes, 3.0, **grid)]
        assert grid_charge_ahead(rows, _NOW, horizon) is charge_ahead(
            rows, _NOW, horizon
        )
    assert grid_charge_ahead([_row(60, 3.0, **grid)], _NOW, 3600.0) is True
    assert grid_charge_ahead([_row(0, 3.0, **grid)], _NOW, 3600.0) is False
    assert grid_charge_ahead([_row(15, 3.0, **grid)], _NOW, 0.0) is False


def test_night_plan_rows_without_import_fields_keep_old_rule() -> None:
    """Real solve_plan battery output: rows lacking grid fields count as grid."""
    plan = build_and_solve(_night_problem(0.0))
    rows = [
        _row(15 * (k + 1), float(kwh) * 4.0) for k, kwh in enumerate(plan.charge_ac_kwh)
    ]
    assert any(r["battery_kw"] > 0 for r in rows)
    assert grid_charge_ahead(rows, _NOW, 86400.0) is charge_ahead(rows, _NOW, 86400.0)
