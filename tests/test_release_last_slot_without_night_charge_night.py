"""The option release_last_slot_without_night_charge (off by default) changes nothing.

With the option absent, at its default or False the behaviour is unchanged. One
synthetic night: the optimizer plan, a writer replay, the financial slot count
and the coordinator's last-slot verdict (through the real handover, with and
without a grid-fed charge ahead) are equal, and the writer attribute
``last_slot_released_no_night_charge`` stays False.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import coordinator as handover_mod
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
from .ems.test_hold_quarter_end_to_end import START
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


# --- Option ON: the night gate through the real coordinator handover ---------
#
# ``_release_run`` runs the real ``_financial_reserve_handover`` on a real
# solved plan, with the third slot of three as the last. Its stand-in for
# ``grid_charge_ahead`` is replaced here by the real function, fed with the
# synthetic night rows below, so the row kinds of the model file
# (``test_reserve_slot_requires_grid_charge_night.py``) reach the gate.

_GRID_FED = {"import_kw": 4.0, "house_load_kw": 1.0, "pv_kw": 0.0}
_PV_FED = {"import_kw": 0.0, "house_load_kw": 1.0, "pv_kw": 4.0}
_LAST_SLOT = "hold_last_slot_reserved"


def _night_rows(**extra) -> list[dict]:
    """Two idle quarters, then one charge row with the given grid fields."""
    rows = [
        {"start": (START + timedelta(minutes=15 * k)).isoformat(), "battery_kw": 0.0}
        for k in (1, 2)
    ]
    rows.append(
        {
            "start": (START + timedelta(minutes=45)).isoformat(),
            "battery_kw": 3.0,
            **extra,
        }
    )
    return rows


class _RealGridAhead:
    """A monkeypatch that keeps the real ``grid_charge_ahead`` on ``rows``."""

    def __init__(self, monkeypatch, rows: list[dict]) -> None:
        self._mp = monkeypatch
        self._rows = rows
        self._real = handover_mod.grid_charge_ahead

    def setattr(self, target, name, value) -> None:
        if name == "grid_charge_ahead":
            rows, real = self._rows, self._real
            value = lambda _rows, now, horizon: real(rows, now, horizon)  # noqa: E731
        self._mp.setattr(target, name, value)


def _gate(monkeypatch, option, rows, day_hold=False) -> tuple:
    out, writer = _release_run(
        _RealGridAhead(monkeypatch, rows), option, None, day_hold
    )
    snap = writer.snapshot()
    return (
        out,
        writer.last_slot_worthy,
        writer.last_slot_released_no_night_charge,
        dict(writer._real.hold_skips_today),
        snap["write_log_today"],
        not writer.last_slot_worthy,  # what the writer passes as reserve_last_slot
    )


async def _plans_equal_off_and_on() -> None:
    """The optimizer plan, floor, writes and slot counts do not move."""
    _, base, base_writes, base_log, base_slots = await _night({})
    cfg, plan, writes, log, slots = await _night({CONF_KEY: True})
    assert cfg.release_last_slot_without_night_charge is True
    assert float(base.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(plan.charge_ac_kwh, base.charge_ac_kwh)
    assert np.array_equal(plan.discharge_ac_kwh, base.discharge_ac_kwh)
    assert np.array_equal(plan.soc_kwh, base.soc_kwh)
    assert plan.emergency_floor_kwh == base.emergency_floor_kwh
    assert writes == base_writes and writes
    assert log == base_log
    assert slots == base_slots


@requires_solver
async def test_on_grid_fed_night_charge_equals_off(monkeypatch) -> None:
    """AC-1: a grid-fed charge ahead keeps the slot; every observable equals OFF."""
    await _plans_equal_off_and_on()
    rows = _night_rows(**_GRID_FED)
    off = _gate(monkeypatch, False, rows)
    on = _gate(monkeypatch, True, rows)
    assert on == off
    out, worthy, released, skips, _log, reserve_last_slot = on
    assert out == {} and worthy is False and released is False
    assert skips == {_LAST_SLOT: 1}
    assert reserve_last_slot is True


@requires_solver
async def test_on_no_charge_ahead_releases_last_slot(monkeypatch) -> None:
    """AC-2: no charge ahead; plan equals OFF, the gate allows the hold, OFF refuses."""
    await _plans_equal_off_and_on()
    rows = _night_rows(**_GRID_FED)[:2]  # only idle quarters ahead
    off = _gate(monkeypatch, False, rows)
    on = _gate(monkeypatch, True, rows)
    assert off[3] == {_LAST_SLOT: 1} and off[0] == {}
    assert off[1] is False and off[2] is False and off[5] is True
    out, worthy, released, skips, _log, reserve_last_slot = on
    assert released is True and worthy is True
    assert reserve_last_slot is False
    assert _LAST_SLOT not in skips
    assert out.get("financial_target") == 55.0


@requires_solver
@pytest.mark.parametrize(
    "extra",
    [
        {"house_load_kw": 1.0, "pv_kw": 0.0},  # import unknown
        {"import_kw": 4.0, "pv_kw": 0.0},  # load unknown
        {"import_kw": 4.0, "house_load_kw": 1.0},  # PV unknown
        {"import_kw": float("nan"), "house_load_kw": 1.0, "pv_kw": 0.0},
        {},  # a row without any grid field (the shape of a bare plan row)
    ],
)
def test_on_unknown_row_values_keep_the_slot(extra, monkeypatch) -> None:
    """AC-3: an unknown import, load or PV value counts as grid-fed, as OFF."""
    rows = _night_rows(**extra)
    off = _gate(monkeypatch, False, rows)
    on = _gate(monkeypatch, True, rows)
    assert on == off
    assert on[2] is False and on[5] is True
    assert on[3] == {_LAST_SLOT: 1}


@requires_solver
def test_on_pv_fed_charge_releases_the_slot(monkeypatch) -> None:
    """AC-4a: a PV-fed charge ahead does not hold the slot back; OFF refuses."""
    rows = _night_rows(**_PV_FED)
    off = _gate(monkeypatch, False, rows)
    on = _gate(monkeypatch, True, rows)
    assert off[3] == {_LAST_SLOT: 1} and off[5] is True
    assert on[2] is True and on[1] is True and on[5] is False
    assert _LAST_SLOT not in on[3]


@requires_solver
@pytest.mark.parametrize("charge", [_PV_FED, None])
def test_on_planned_day_hold_keeps_the_slot(charge, monkeypatch) -> None:
    """AC-4b: with a day hold planned the slot stays held back."""
    rows = _night_rows(**charge) if charge else _night_rows()[:2]
    off = _gate(monkeypatch, False, rows, day_hold=True)
    on = _gate(monkeypatch, True, rows, day_hold=True)
    assert on == off
    assert on[2] is False and on[5] is True
    assert on[3] == {_LAST_SLOT: 1}


# --- Diagnostics field ``last_slot_released_no_night_charge`` ----------------


def _diag_block(monkeypatch, option, rows) -> dict:
    from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

    _out, writer = _release_run(_RealGridAhead(monkeypatch, rows), option, None, False)
    return backup_reserve_block(writer)


@requires_solver
@pytest.mark.parametrize("variant", ["absent", "default", "explicit_false"])
def test_diagnostics_field_false_and_block_equal_with_option_off(
    variant, monkeypatch
) -> None:
    """Option off: the field is False and every other key equals the absent block."""
    option = {"absent": None, "default": DEFAULT_VALUE, "explicit_false": False}[
        variant
    ]
    rows = _night_rows()[:2]  # no charge ahead: the case the option would release
    block = _diag_block(monkeypatch, option, rows)
    absent = _diag_block(monkeypatch, None, rows)
    assert block["last_slot_released_no_night_charge"] is False
    assert block == absent


@requires_solver
def test_diagnostics_field_false_with_option_on_and_grid_charge(monkeypatch) -> None:
    rows = _night_rows(**_GRID_FED)
    block = _diag_block(monkeypatch, True, rows)
    off = _diag_block(monkeypatch, False, rows)
    assert block["last_slot_released_no_night_charge"] is False
    assert block == off


@requires_solver
def test_diagnostics_field_true_with_option_on_and_no_charge(monkeypatch) -> None:
    rows = _night_rows()[:2]
    block = _diag_block(monkeypatch, True, rows)
    off = _diag_block(monkeypatch, False, rows)
    assert block["last_slot_released_no_night_charge"] is True
    assert off["last_slot_released_no_night_charge"] is False


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
