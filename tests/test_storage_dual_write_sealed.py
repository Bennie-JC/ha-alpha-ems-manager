"""Atomic sealed cursor across the old and new stores (flag on, tests only)."""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import storage_dual_write as dw
from custom_components.alpha_ems_manager.ems_flow_store import NetReturnStore
from custom_components.alpha_ems_manager.ems_quarter_store import EmsQuarterStore
from custom_components.alpha_ems_manager.ems_runtime_store import EmsRuntimeStore
from custom_components.alpha_ems_manager.storage import LearningStore
from custom_components.alpha_ems_manager.storage_migration import STEP_VERIFIED

D1, D2 = date(2026, 3, 1), date(2026, 3, 2)
TZ = ZoneInfo("Europe/Amsterdam")
RECORD: dict[str, Any] = {"tz": "Europe/Amsterdam", "n": 96, "m": [0.1] * 96}


async def _setup(hass: HomeAssistant):
    learning = LearningStore(hass, "entry1")
    await learning.async_load("Europe/Amsterdam")
    quarter = EmsQuarterStore(hass, "entry1")
    flow = NetReturnStore(hass, "entry1")
    runtime = EmsRuntimeStore(hass, "entry1")
    for s in (quarter, flow, runtime):
        await s.async_load()
    return learning, quarter, flow, runtime


def _seal(learning: LearningStore, day: date, eur: float = 0.5) -> None:
    rec = learning.get_or_create(day, TZ)
    rec.note_final_benefit(finalized_at="t", benefit_eur=eur, basis_version="v1")
    learning.seal_day(day, eur)


def _kwargs(day: date, stores):
    learning, quarter, flow, runtime = stores
    return {
        "day": day.isoformat(),
        "day_record": RECORD,
        "sealed_row": {"bf": {"v": 0.5}},
        "runtime": {},
        "quarter_store": quarter,
        "flow_store": flow,
        "runtime_store": runtime,
        "learning": learning,
    }


def _stored(hass_storage) -> dict[str, Any]:
    (key,) = [k for k in hass_storage if k.endswith(".learning")]
    return hass_storage[key]["data"]


async def test_flag_off_does_nothing(hass: HomeAssistant, hass_storage) -> None:
    stores = await _setup(hass)
    _seal(stores[0], D1)
    assert await dw.dual_write_sealed_day(**_kwargs(D1, stores)) is False
    assert dw.converge_sealed_cursor(learning=stores[0], flow_store=stores[2]) == 0
    assert stores[2].sealed_through is None
    assert hass_storage == {}


async def test_old_document_has_rows_and_cursor_in_one_save(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    stores = await _setup(hass)
    _seal(stores[0], D1)
    assert await dw.dual_write_sealed_day(**_kwargs(D1, stores)) is True
    doc = _stored(hass_storage)
    assert doc["sealed"]["through"] == "2026-03-01"
    assert "bf" in doc["days"]["2026-03-01"]
    assert dw.old_document_consistent(doc)
    assert stores[2].sealed_through == "2026-03-01"


async def test_crash_before_old_save_leaves_both_on_disk_unchanged(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    stores = await _setup(hass)
    _seal(stores[0], D1)

    async def boom() -> None:
        raise RuntimeError("crash")

    monkeypatch.setattr(stores[0], "async_save_now", boom)
    with pytest.raises(RuntimeError):
        await dw.dual_write_sealed_day(**_kwargs(D1, stores))
    assert hass_storage == {}
    assert stores[2].sealed_through is None


async def test_crash_after_old_save_converges_on_restart(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    stores = await _setup(hass)
    _seal(stores[0], D1)
    _seal(stores[0], D2)

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("crash")

    monkeypatch.setattr(stores[1], "put_day", boom)
    with pytest.raises(RuntimeError):
        await dw.dual_write_sealed_day(**_kwargs(D2, stores))
    # The old document on disk is complete and consistent; the new one is behind.
    doc = _stored(hass_storage)
    assert doc["sealed"]["through"] == "2026-03-02"
    assert dw.old_document_consistent(doc)
    # Restart: reload the old store, empty new flow store, converge.
    learning = LearningStore(hass, "entry1")
    await learning.async_load("Europe/Amsterdam")
    flow = NetReturnStore(hass, "entry1")
    await flow.async_load()
    assert flow.sealed_through is None
    assert dw.converge_sealed_cursor(learning=learning, flow_store=flow) == 2
    assert flow.sealed_through == "2026-03-02" == learning.sealed_through.isoformat()
    assert dw.converge_sealed_cursor(learning=learning, flow_store=flow) == 0


async def test_inconsistent_old_document_is_not_written(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(const, "STORAGE_LAYOUT_COMPAT", True)
    stores = await _setup(hass)
    stores[0].get_or_create(D1, TZ)  # no bf row
    stores[0].seal_day(D1, 0.5)  # cursor without its row
    assert await dw.dual_write_sealed_day(**_kwargs(D1, stores)) is False
    assert hass_storage == {}
    assert stores[2].sealed_through is None


def test_consistency_check_edges() -> None:
    assert dw.old_document_consistent({})
    assert not dw.old_document_consistent({"sealed": {"through": "2026-03-02"}})
    assert not dw.old_document_consistent(
        {"sealed": {"through": "2026-03-02"}, "days": {"2026-03-01": {"bf": {}}}}
    )


def _coord(stores, verified: bool):
    from types import SimpleNamespace

    learning, quarter, flow, runtime = stores
    marker = {"steps": [STEP_VERIFIED]} if verified else None
    return SimpleNamespace(
        store=learning,
        quarter_store=quarter,
        net_return_store=flow,
        runtime_store=runtime,
        storage_marker=marker,
    )


async def test_runtime_switch_follows_the_verified_marker(
    hass: HomeAssistant, hass_storage
) -> None:
    assert const.STORAGE_LAYOUT_COMPAT is False
    stores = await _setup(hass)
    _seal(stores[0], D1)
    off = _coord(stores, verified=False)
    assert not dw.compat_enabled(off)
    assert await dw.dual_write_sealed_day(**_kwargs(D1, stores), coord=off) is False
    assert (
        dw.converge_sealed_cursor(learning=stores[0], flow_store=stores[2], coord=off)
        == 0
    )
    assert hass_storage == {}
    on = _coord(stores, verified=True)
    assert dw.compat_enabled(on)
    assert await dw.dual_write_sealed_day(**_kwargs(D1, stores), coord=on) is True
    assert stores[2].sealed_through == "2026-03-01"
    assert stores[1].get_day("2026-03-01") is not None


async def test_sealing_pass_hook_skips_missing_stores_and_survives_errors(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    stores = await _setup(hass)
    record = _seal(stores[0], D1) or stores[0].days[D1]
    coord = object.__new__(AlphaEmsCoordinator)
    for name, value in vars(_coord(stores, verified=True)).items():
        object.__setattr__(coord, name, value)
    object.__setattr__(coord, "quarter_store", None)
    await coord._dual_write_sealed(D1, record)  # a store is None: skipped
    assert stores[2].sealed_through is None
    object.__setattr__(coord, "quarter_store", stores[1])

    async def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(stores[0], "async_save_now", boom)
    await coord._dual_write_sealed(D1, record)  # raises inside: swallowed
    assert stores[2].sealed_through is None


async def test_the_gap_marker_travels_through_the_dual_write(
    hass: HomeAssistant, hass_storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.alpha_ems_manager import coordinator as coordinator_module
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    stores = await _setup(hass)
    record = stores[0].get_or_create(D1, TZ)
    record.note_final_benefit(
        finalized_at="t", benefit_eur=0.5, basis_version="v1", gap_quarters=3
    )
    coord = object.__new__(AlphaEmsCoordinator)
    for name, value in vars(_coord(stores, verified=True)).items():
        object.__setattr__(coord, name, value)
    seen: dict[str, Any] = {}

    async def capture(**kwargs: Any) -> bool:
        seen.update(kwargs)
        return True

    monkeypatch.setattr(coordinator_module, "dual_write_sealed_day", capture)
    await coord._dual_write_sealed(D1, record)
    assert seen["sealed_row"]["bf"]["gq"] == 3
    # and the restart convergence mirrors the same dict
    stores[0].seal_day(D1, 0.5)
    mirrored: list[Any] = []

    class _Flow:
        loaded: ClassVar[dict[str, Any]] = {}

        def seal_daily_day(self, day: str, row: dict[str, Any]) -> bool:
            mirrored.append(row)
            return True

        def schedule_save(self, _data: Any) -> None:
            return None

    assert (
        dw.converge_sealed_cursor(learning=stores[0], flow_store=_Flow(), coord=coord)
        == 1
    )
    assert mirrored[0]["bf"]["gq"] == 3
