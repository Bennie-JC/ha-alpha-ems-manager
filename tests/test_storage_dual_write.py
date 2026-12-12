"""Dual write of a finalized day: off by default, consistent when on (tests only)."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import storage_dual_write as dw
from custom_components.alpha_ems_manager.ems_flow_store import NetReturnStore
from custom_components.alpha_ems_manager.ems_quarter_store import EmsQuarterStore
from custom_components.alpha_ems_manager.ems_runtime_store import EmsRuntimeStore

DAY = "2026-03-02"
RECORD: dict[str, Any] = {"tz": "Europe/Amsterdam", "n": 96, "m": [0.1] * 96}
ROW: dict[str, Any] = {"load": 10.5, "pv": 3.25, "bf": {"a": 1.0}}
RUNTIME: dict[str, Any] = {
    "balance": {"n": 7},
    "last_finalized": "2026-03-02T23:45:00+00:00",
    "execution": {"record": {"run_id": "run-1"}},
}


class _Learning:
    def __init__(self) -> None:
        self.saves = 0

    def schedule_save(self) -> None:
        self.saves += 1


async def _stores(hass: HomeAssistant):
    quarter = EmsQuarterStore(hass, "entry1", now=lambda: _now())
    flow = NetReturnStore(hass, "entry1")
    runtime = EmsRuntimeStore(hass, "entry1")
    await quarter.async_load()
    await flow.async_load()
    await runtime.async_load()
    return quarter, flow, runtime


def _now():
    from datetime import UTC, datetime

    return datetime(2026, 3, 3, 12, 0, tzinfo=UTC)


def _write(stores, learning):
    quarter, flow, runtime = stores
    return dw.dual_write_day(
        day=DAY,
        day_record=RECORD,
        sealed_row=ROW,
        runtime=RUNTIME,
        quarter_store=quarter,
        flow_store=flow,
        runtime_store=runtime,
        learning=learning,
    )


def test_flag_defaults_off_and_is_not_an_option() -> None:
    assert const.STORAGE_LAYOUT_COMPAT is False
    root = pathlib.Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    users = sorted(
        p.name
        for p in root.rglob("*")
        if p.is_file()
        and p.suffix in {".py", ".json"}
        and "STORAGE_LAYOUT_COMPAT" in p.read_text()
    )
    assert users == ["const.py", "storage_dual_write.py", "storage_reader.py"]
    assert not any(
        "storage_layout_compat" in p.read_text().lower()
        for p in (root / "translations").glob("*.json")
    )


def test_dual_write_module_is_wired_only_into_startup_and_sealing() -> None:
    root = pathlib.Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    users = sorted(
        [
            p.name
            for p in root.rglob("*.py")
            if "storage_dual_write" in p.read_text()
            or "dual_write_day" in p.read_text()
        ]
    )
    assert users == ["__init__.py", "coordinator.py", "storage_dual_write.py"]


async def test_flag_off_writes_nothing(hass: HomeAssistant, hass_storage) -> None:
    stores = await _stores(hass)
    learning = _Learning()
    assert _write(stores, learning) is False
    for store in stores:
        await store.async_flush()
    quarter, flow, runtime = stores
    assert quarter.get_day(DAY) is None
    assert flow.sealed_through is None
    assert runtime.document() == {"cursor": {}}
    assert learning.saves == 0
    assert hass_storage == {}


async def test_flag_on_writes_both_stores_consistently(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    stores = await _stores(hass)
    learning = _Learning()
    assert _write(stores, learning) is True
    quarter, flow, runtime = stores
    assert quarter.get_day(DAY) == RECORD
    assert flow.sealed_through == DAY
    assert flow.daily["days"][DAY]["load"] == 10.5
    for key, value in RUNTIME.items():
        assert runtime.get(key) == value
    assert learning.saves == 1
    for store in stores:
        await store.async_flush()
    assert any(key.endswith(".runtime") for key in hass_storage)


async def test_flag_on_old_write_survives_a_refused_new_write(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    quarter, flow, runtime = await _stores(hass)
    runtime._read_only = True
    learning = _Learning()
    assert _write((quarter, flow, runtime), learning) is True
    assert runtime.document() == {"cursor": {}}
    assert learning.saves == 1
