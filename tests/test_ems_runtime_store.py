"""EmsRuntimeStore and convert_runtime: cursor, replay guard, round trip, corrupt."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util.dt import utcnow
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.alpha_ems_manager.ems_runtime_store import EmsRuntimeStore
from custom_components.alpha_ems_manager.storage_layout import convert_runtime

KEY = "alpha_ems_manager.entry1.runtime"
T0 = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)

LEARNING: dict[str, Any] = {
    "days": {},
    "balance": {"n": 7, "sum_abs": 1.234567891},
    "last_finalized": "2026-03-02T09:45:00+00:00",
    "open_integration": {"quarter": "2026-03-02T10:00:00+00:00", "kwh": 0.0123456789},
    "execution": {
        "revisions": {"plan-a": {"revision": 3}},
        "record": {"run_id": "run-1", "target_kw": 2.5},
    },
}
LEDGER: dict[str, Any] = {
    "version": 1,
    "last_slot_start": {
        "dp": "2026-03-02T09:45:00+00:00",
        "lp": "2026-03-02T09:30:00+00:00",
        "baseline": "2026-03-02T09:30:00+00:00",
    },
    "weeks": {},
}


def test_converted_cursor_equals_old_last_slot_start() -> None:
    out = convert_runtime(LEARNING, LEDGER)
    assert out["cursor"] == LEDGER["last_slot_start"]


def test_converter_is_pure_and_copies() -> None:
    before = copy.deepcopy((LEARNING, LEDGER))
    out = convert_runtime(LEARNING, LEDGER)
    out["execution"]["record"]["run_id"] = "changed"
    assert before == (LEARNING, LEDGER)
    assert convert_runtime(LEARNING, LEDGER) == convert_runtime(LEARNING, LEDGER)


def test_converter_leaves_absent_sections_absent() -> None:
    out = convert_runtime({"days": {}}, {})
    assert out == {"cursor": {}}


async def test_replay_at_or_before_cursor_adds_nothing(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    store.load_converted(convert_runtime(LEARNING, LEDGER))
    cursor = datetime.fromisoformat(LEDGER["last_slot_start"]["lp"])
    assert store.commit_slot("lp", cursor) is False
    assert store.commit_slot("lp", cursor - timedelta(minutes=15)) is False
    assert store.cursor()["lp"] == cursor
    assert store.commit_slot("lp", cursor + timedelta(minutes=15)) is True
    assert store.cursor()["lp"] == cursor + timedelta(minutes=15)


async def test_cursor_survives_flush_and_reload(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    store.load_converted(convert_runtime(LEARNING, LEDGER))
    await store.async_flush()
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.commit_slot("dp", datetime(2026, 3, 2, 9, 45, tzinfo=UTC)) is False


async def test_execution_and_balance_round_trip_exactly(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    store.load_converted(convert_runtime(LEARNING, LEDGER))
    await store.async_flush()
    assert hass_storage[KEY]["data"]["execution"] == LEARNING["execution"]
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("execution") == LEARNING["execution"]
    assert reloaded.get("balance") == LEARNING["balance"]
    assert reloaded.get("open_integration") == LEARNING["open_integration"]
    assert reloaded.get("last_finalized") == LEARNING["last_finalized"]
    assert reloaded.execution_record() == LEARNING["execution"]["record"]


async def test_live_claim_is_not_reset_by_reload(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"execution": LEARNING["execution"], "cursor": {}},
    }
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.execution_record() == {"run_id": "run-1", "target_kw": 2.5}
    assert store.read_only is False


async def test_set_section_saves_after_delay(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.set_section("last_finalized", "2026-03-02T10:00:00+00:00")
    assert KEY not in hass_storage
    async_fire_time_changed(hass, utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert hass_storage[KEY]["data"]["last_finalized"] == "2026-03-02T10:00:00+00:00"


@pytest.mark.parametrize(
    "bad",
    [
        {"cursor": {"lp": "not a date"}},
        {"cursor": {"lp": "2026-03-02T09:30:00"}},
        {"cursor": []},
        {"execution": "x", "cursor": {}},
        {"last_finalized": 5, "cursor": {}},
        [],
    ],
)
async def test_corrupt_document_is_empty_read_only_and_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any], bad: Any
) -> None:
    hass_storage[KEY] = {"version": 1, "key": KEY, "data": bad}
    snapshot = copy.deepcopy(hass_storage[KEY])
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.read_only is True
    assert store.document() == {"cursor": {}}
    assert store.commit_slot("lp", T0) is False
    assert store.set_section("balance", {"n": 1}) is False
    assert store.load_converted(convert_runtime(LEARNING, LEDGER)) is False
    await store.async_flush()
    async_fire_time_changed(hass, utcnow() + timedelta(seconds=60))
    await hass.async_block_till_done()
    assert hass_storage[KEY] == snapshot


async def test_remove_deletes_the_file(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    store.set_section("balance", {"n": 1})
    await store.async_flush()
    assert KEY in hass_storage
    await store.async_remove()
    assert KEY not in hass_storage


def test_store_is_wired_only_into_the_coordinator_for_the_error_trend() -> None:
    import pathlib

    root = pathlib.Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    users = [
        p.name
        for p in root.rglob("*.py")
        if "EmsRuntimeStore" in p.read_text() or "convert_runtime" in p.read_text()
    ]
    # The coordinator holds it for the forecast error trend (#2146);
    # storage_migration.py (passive, itself unwired) is the only other user.
    assert sorted(users) == [
        "coordinator.py",
        "ems_runtime_store.py",
        "storage_layout.py",
        "storage_migration.py",
    ]


async def test_forecast_error_trend_round_trip_and_corrupt_reset(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend

    payload = ErrorTrend().to_dict()
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.set_section("forecast_error_trend", payload)
    await store.async_flush()
    assert hass_storage[KEY]["data"]["forecast_error_trend"] == payload
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("forecast_error_trend") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"forecast_error_trend": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("forecast_error_trend") is None
    assert reloaded.set_section("forecast_error_trend", payload)  # not read-only


async def test_load_error_trend_samples_survive_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from datetime import date
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import diagnostics
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

    trend = ErrorTrend()
    trend.record(
        "load", "champ", date(2027, 1, 5), ForecastScore(0.2, 5.0, 0, 0, 0, 1.0, 7)
    )
    trend.record(
        "load", "champ", date(2027, 1, 6), ForecastScore(0.1, 4.0, 0, 0, 0, 1.0, 22)
    )
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.set_section("forecast_error_trend", trend.to_dict())
    await store.async_flush()
    fresh_store = EmsRuntimeStore(hass, "entry1")
    await fresh_store.async_load()
    restored = ErrorTrend.from_dict(fresh_store.get("forecast_error_trend"))
    before = diagnostics.runtime_store_diagnostics(
        SimpleNamespace(forecast_error_trend=trend)
    )["load_error_trend_samples"]
    after = diagnostics.runtime_store_diagnostics(
        SimpleNamespace(forecast_error_trend=restored)
    )["load_error_trend_samples"]
    assert before == 29
    assert after == before


async def test_achievable_power_round_trip_missing_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()  # no section: loads
    assert store.get("achievable_power") is None
    payload = {"bands": {}}
    assert store.set_section("achievable_power", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("achievable_power") == payload
    # A section with the additive guard fields round-trips unchanged.
    guarded = {
        "bands": {},
        "auto": {
            "charge_50_70": {
                "auto_applied_since": "2027-01-01T00:00:00+00:00",
                "confirmations": 4,
                "guard_reason": None,
            }
        },
    }
    assert again.set_section("achievable_power", guarded)
    await again.async_flush()
    third = EmsRuntimeStore(hass, "entry1")
    await third.async_load()
    assert third.get("achievable_power") == guarded
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"achievable_power": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("achievable_power") is None
    assert reloaded.set_section("achievable_power", payload)  # not read-only
    with pytest.raises(KeyError):
        reloaded.set_section("unknown_section", {})


async def test_wear_exposure_round_trip_missing_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()  # no section: loads
    assert store.get("wear_exposure") is None
    payload = {"days": {"2026-01-01": {"quarters": 1}}, "last_soc_percent": 50.0}
    assert store.set_section("wear_exposure", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("wear_exposure") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"wear_exposure": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("wear_exposure") is None
    assert reloaded.set_section("wear_exposure", payload)  # not read-only


async def test_capacity_trend_round_trip_old_store_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {  # an old store without the section still loads
        "version": 1,
        "key": KEY,
        "data": {"wear_exposure": {"days": {}}, "cursor": {}},
    }
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.get("capacity_trend") is None
    payload = {"factor": 1.1, "status": "raising", "last_direction": 1}
    assert store.set_section("capacity_trend", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("capacity_trend") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"capacity_trend": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("capacity_trend") is None
    assert reloaded.set_section("capacity_trend", payload)  # not read-only


async def test_advice_state_round_trip_old_store_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {  # an old store without the section still loads
        "version": 1,
        "key": KEY,
        "data": {"capacity_trend": {"factor": 1.0}, "cursor": {}},
    }
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.get("advice_state") is None
    payload = {"topics": {"reserve": {"pending": None, "streak": 1}}}
    assert store.set_section("advice_state", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("advice_state") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"advice_state": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("advice_state") is None
    assert reloaded.set_section("advice_state", payload)  # not read-only


async def test_bias_correction_round_trip_old_store_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {  # an old store without the section still loads
        "version": 1,
        "key": KEY,
        "data": {"advice_state": {"topics": {}}, "cursor": {}},
    }
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.get("bias_correction") is None
    payload = {"v": 1, "load": {"factor": 0.95}, "pv": {"factor": 1.02}}
    assert store.set_section("bias_correction", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("bias_correction") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"bias_correction": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("bias_correction") is None
    assert reloaded.set_section("bias_correction", payload)  # not read-only


async def test_reserve_raise_round_trip_old_store_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"advice_state": {"topics": {}}, "cursor": {}},
    }
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.get("reserve_raise") is None
    payload = {"v": 1, "raise_percent": 2, "evidence_days": 20}
    assert store.set_section("reserve_raise", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("reserve_raise") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"reserve_raise": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("reserve_raise") is None
    assert reloaded.set_section("reserve_raise", payload)


async def test_battery_counter_samples_round_trip_old_store_and_malformed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"advice_state": {"topics": {}}, "cursor": {}},
    }
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    assert store.get("battery_counter_samples") is None
    payload = {"v": 1, "counters": {"c": [["2027-01-02T10:00:00+00:00", 1.0]]}}
    assert store.set_section("battery_counter_samples", payload)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry1")
    await again.async_load()
    assert again.get("battery_counter_samples") == payload
    hass_storage[KEY] = {
        "version": 1,
        "key": KEY,
        "data": {"battery_counter_samples": "corrupt", "cursor": {}},
    }
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("battery_counter_samples") is None
    assert reloaded.set_section("battery_counter_samples", payload)
