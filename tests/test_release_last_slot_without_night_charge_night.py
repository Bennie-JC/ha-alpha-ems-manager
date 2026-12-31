"""The option release_last_slot_without_night_charge (off by default) changes nothing.

With the option absent, at its default or False the behaviour is unchanged. One
synthetic night: the optimizer plan, a writer replay, the financial slot count
and the coordinator's last-slot verdict (through the real handover, with and
without a grid-fed charge ahead) are equal, and the writer attribute
``last_slot_released_no_night_charge`` stays False.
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
    CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE as CONF_KEY,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE as DEFAULT_VALUE,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .ems.integration.conftest import requires_solver
from .test_backup_reserve_writer import Driver, FakeHub, _fin
from .test_financial_reserve_handover import _release_run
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
    assert driver.writer.last_slot_released_no_night_charge is False
    slots = [_financial_plan_slots(a, p) for a in (False, True) for p in (False, True)]
    return config, plan, list(hub.writes), snap["write_log_today"], slots


def test_option_defaults_off() -> None:
    assert DEFAULT_VALUE is False
    assert _config({}).release_last_slot_without_night_charge is False
    assert _config({CONF_KEY: True}).release_last_slot_without_night_charge is True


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


@requires_solver
@pytest.mark.parametrize("grid_ahead", [False, True])
def test_night_handover_verdict_equal_to_absent(grid_ahead, monkeypatch) -> None:
    """Absent, default and False give the same handover, reserve and verdict."""
    results = []
    for variant in ("absent", "default", "explicit_false"):
        option = {"absent": None, "default": DEFAULT_VALUE, "explicit_false": False}[
            variant
        ]
        out, writer = _release_run(monkeypatch, option, grid_ahead, False)
        results.append(
            (
                out,
                writer.last_slot_worthy,
                writer.last_slot_released_no_night_charge,
                dict(writer._real.hold_skips_today),
                writer.snapshot()["write_log_today"],
            )
        )
    assert results[0] == results[1] == results[2]
    assert results[0][2] is False
    assert results[0][3] == {"hold_last_slot_reserved": 1}


async def test_night_plan_equal_with_option_true() -> None:
    """The option does not touch the optimizer plan or a plain writer replay."""
    base_cfg, base, base_writes, base_log, base_slots = await _night({})
    cfg, plan, writes, log, slots = await _night({CONF_KEY: True})
    assert cfg.release_last_slot_without_night_charge is True
    assert cfg.release_last_slot_without_night_charge != (
        base_cfg.release_last_slot_without_night_charge
    )
    assert np.array_equal(plan.charge_ac_kwh, base.charge_ac_kwh)
    assert np.array_equal(plan.discharge_ac_kwh, base.discharge_ac_kwh)
    assert np.array_equal(plan.soc_kwh, base.soc_kwh)
    assert plan.emergency_floor_kwh == base.emergency_floor_kwh
    assert writes == base_writes and writes
    assert log == base_log
    assert slots == base_slots
