"""PurchaseValueStore: persistence, restart, migration, feed, diagnostics, sensor."""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry, ems_runner
from custom_components.alpha_ems_manager.diagnostics import (
    _purchase_value_block,
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems_purchase_value_store import (
    REASON_SOC_MISMATCH,
    PurchaseValueStore,
    purchase_value_view,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows
from custom_components.alpha_ems_manager.sensor import (
    _ng_decision_explanation_attributes,
)

from .ems.integration.conftest import requires_solver

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.purchase_value"
VIEW_KEYS = {
    "average_price_eur_kwh",
    "total_value_eur",
    "cost_per_available_kwh_eur",
    "kwh",
    "reason",
}
TZ = ZoneInfo("Europe/Amsterdam")
T0 = datetime(2027, 3, 10, 9, 0, tzinfo=TZ)
Q0 = T0.astimezone(UTC).isoformat()


async def _restart(hass: HomeAssistant, entry: str = ENTRY) -> PurchaseValueStore:
    store = PurchaseValueStore(hass, entry)
    await store.async_load()
    return store


def _fed(store: PurchaseValueStore) -> None:
    assert store.feed_quarter(Q0, 2.0, 0.0, 0.30, 0.10, 1.0, 5.0)
    assert store.feed_quarter(
        (T0 + timedelta(minutes=15)).astimezone(UTC).isoformat(),
        2.0,
        1.0,
        0.10,
        0.05,
        1.0,
        6.0,
    )


async def test_save_restart_restores_kwh_value_and_average(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    _fed(store)
    before = store.view(90.0, 0.0)
    await store.async_flush()
    assert KEY in hass_storage
    again = await _restart(hass)
    assert again.state == store.state
    assert again.last_quarter == store.last_quarter
    assert again.view(90.0, 0.0) == before
    assert before["kwh"] == pytest.approx(3.0)
    assert before["average_price_eur_kwh"] == pytest.approx(0.2)


async def test_a_quarter_already_fed_is_ignored(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.feed_quarter(Q0, 1.0, 0.0, 0.3, 0.1, 1.0, None)
    assert not store.feed_quarter(Q0, 1.0, 0.0, 0.3, 0.1, 1.0, None)
    assert store.state.kwh_dc == 1.0


FROZEN_V1 = {
    "version": 1,
    "minor_version": 1,
    "key": KEY,
    "data": {
        "kwh_dc": 4.0,
        "value_eur": 0.8,
        "unknown_reason": None,
        "shortfall_kwh": 0.0,
        "last_quarter": Q0,
        "soc_kwh": 5.0,
    },
}


async def test_older_major_version_migrates_without_losing_data(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = json.loads(json.dumps(FROZEN_V1))
    doc["version"] = 0
    hass_storage[KEY] = doc
    store = await _restart(hass)
    assert not store.read_only
    assert store.state.kwh_dc == 4.0 and store.state.value_eur == 0.8
    assert store.last_quarter == Q0


async def test_newer_major_version_is_refused_and_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = json.loads(json.dumps(FROZEN_V1))
    doc["version"] = 7
    hass_storage[KEY] = json.loads(json.dumps(doc))
    store = await _restart(hass)
    assert store.read_only and store.state.kwh_dc == 0.0
    store.feed_quarter(Q0, 1.0, 0.0, 0.3, 0.1, 1.0, None)
    await store.async_flush()
    assert hass_storage[KEY] == doc


async def test_unreadable_document_is_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {"version": 1, "minor_version": 1, "key": KEY, "data": {}}
    store = await _restart(hass)
    assert store.read_only


async def test_soc_mismatch_after_restart_is_unknown_not_zero(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = json.loads(json.dumps(FROZEN_V1))
    store = await _restart(hass)
    # Stored SoC 5.0 kWh of a 10 kWh battery; measured 8.0 kWh is 30 % apart.
    assert not store.verify_soc(None, 10.0)  # pending without a measurement
    assert store.verify_soc(8.0, 10.0)
    view = store.view(90.0, 0.0)
    assert view["reason"] == REASON_SOC_MISMATCH
    assert view["kwh"] is None and view["total_value_eur"] is None
    assert view["average_price_eur_kwh"] is None


async def test_soc_within_tolerance_keeps_the_restored_stock(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = json.loads(json.dumps(FROZEN_V1))
    store = await _restart(hass)
    assert store.verify_soc(5.5, 10.0)
    view = store.view(90.0, 0.0)
    assert view["reason"] is None and view["kwh"] == 4.0
    assert view["average_price_eur_kwh"] == pytest.approx(0.2)


async def test_unknown_survives_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    store.feed_quarter(Q0, 1.0, 0.0, None, None, 1.0, 5.0)
    await store.async_flush()
    again = await _restart(hass)
    assert again.view(90.0, 0.0)["reason"] == "unknown_price"


async def test_view_of_a_missing_store_is_none_with_a_reason() -> None:
    view = purchase_value_view(SimpleNamespace())
    assert set(view) == VIEW_KEYS
    assert view["kwh"] is None and view["reason"] == "not_available"


# --- the quarter feed through the real runner call site ----------------------


def _flows(charge_w: float, discharge_w: float = 0.0, pv_w: float = 0.0) -> Any:
    return PowerFlows(
        house_load_w=0.0,
        pv_w=pv_w,
        battery_charge_w=charge_w,
        battery_discharge_w=discharge_w,
        grid_import_w=charge_w,
        grid_export_w=0.0,
    )


def _drive(store, minutes: int, *, charge_w=2000.0, pv_w=0.0, soc=50.0):
    """Run the real ``feed_net_return`` every minute with a real flow meter."""
    meter = BatteryFlowMeter(TZ)
    state = {"flows": _flows(charge_w, pv_w=pv_w)}
    rows = [(T0 + timedelta(minutes=15 * i), 0.0, 0.30, 0.10) for i in range(-1, 8)]
    coord = SimpleNamespace(
        net_return_store=None,
        read_flows=lambda: state["flows"],
        read_soc_percent=lambda: soc,
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        priced_quarters=lambda: rows,
        insight=None,
        battery_flow_meter=meter,
        purchase_value_store=store,
    )
    runner = ems_runner.ShadowRunner()
    view = SimpleNamespace(tz=TZ)
    for minute in range(minutes + 1):
        now = T0 + timedelta(minutes=minute)
        meter.add_sample(now, state["flows"].battery_charge_w)
        runner.feed_net_return(coord, now, view)
    return runner, coord


async def test_runner_feeds_each_closed_quarter_once(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    _drive(store, 31)
    # 2 kW for 15 minutes = 0.5 kWh per quarter at the import price 0.30.
    assert store.last_quarter is not None
    assert store.state.kwh_dc == pytest.approx(1.0, abs=0.1)
    assert store.view(90.0, 0.0)["average_price_eur_kwh"] == pytest.approx(0.30)


async def test_runner_values_pv_charge_at_the_floored_export_price(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    _drive(store, 31, pv_w=2000.0)
    assert store.state.kwh_dc > 0
    assert store.view(90.0, 0.0)["average_price_eur_kwh"] == pytest.approx(0.10)


async def test_runner_without_a_store_feeds_nothing(hass: HomeAssistant) -> None:
    runner, _coord = _drive(None, 31)
    assert runner.net_totals is not None


async def test_runner_marks_a_lost_quarter_unknown(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    runner, coord = _drive(store, 16)
    coord.battery_flow_meter = BatteryFlowMeter(TZ)  # meter data lost
    for minute in (47, 48):
        runner.feed_net_return(
            coord, T0 + timedelta(minutes=minute), SimpleNamespace(tz=TZ)
        )
    assert store.view(90.0, 0.0)["reason"] == "unknown_flow"


async def test_runner_waits_for_the_soc_check_after_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = json.loads(json.dumps(FROZEN_V1))
    doc["data"]["last_quarter"] = (T0 - timedelta(hours=1)).astimezone(UTC).isoformat()
    hass_storage[KEY] = doc
    store = await _restart(hass)
    _drive(store, 31, soc=90.0)  # stored 5 kWh vs measured 9 kWh of 10
    assert store.view(90.0, 0.0)["reason"] == REASON_SOC_MISMATCH


# --- diagnostics and sensor readers ------------------------------------------


async def test_diagnostics_block_has_the_documented_keys(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    _fed(store)
    coord = SimpleNamespace(purchase_value_store=store, config=None)
    block = _purchase_value_block(coord)
    assert set(block) == VIEW_KEYS
    assert block["kwh"] == pytest.approx(3.0)
    assert block["average_price_eur_kwh"] == pytest.approx(0.2)
    assert block["reason"] is None or block["reason"].startswith("unknown_")


async def test_report_builder_carries_the_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    assert isinstance(coordinator.purchase_value_store, PurchaseValueStore)
    coordinator.purchase_value_store.feed_quarter(Q0, 2.0, 0.0, 0.3, 0.1, 1.0, None)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert set(payload["purchase_value"]) == VIEW_KEYS
    assert payload["purchase_value"]["kwh"] == pytest.approx(2.0)


def test_sensor_attribute_carries_the_view_and_none_with_a_reason() -> None:
    from tests.test_sensor_insight import _explanation, _explanation_sensor

    sensor = _explanation_sensor("en", _explanation(True))
    attrs = sensor.extra_state_attributes
    assert set(attrs["purchase_value"]) == VIEW_KEYS
    assert attrs["purchase_value"]["kwh"] is None
    assert attrs["purchase_value"]["reason"] == "not_available"


async def test_sensor_attribute_reads_the_store(hass: HomeAssistant) -> None:
    from tests.test_sensor_insight import _explanation

    store = await _restart(hass)
    _fed(store)
    coord = SimpleNamespace(
        insight=None,
        decision_explanation=_explanation(True),
        purchase_value_store=store,
    )
    attrs = _ng_decision_explanation_attributes(coord)
    assert attrs["purchase_value"]["kwh"] == pytest.approx(3.0)


# --- wiring: reload, stop, unload, removal -----------------------------------


async def test_inventory_survives_a_config_entry_reload(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    store = setup_integration.runtime_data.purchase_value_store
    _fed(store)
    before = store.view(90.0, 0.0)
    assert await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    after = setup_integration.runtime_data.purchase_value_store
    assert after is not store
    assert after.view(90.0, 0.0) == before


async def test_flushed_on_ha_stop(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    _fed(setup_integration.runtime_data.purchase_value_store)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    key = KEY.replace(ENTRY, setup_integration.entry_id)
    assert hass_storage[key]["data"]["grid"]["kwh_dc"] == pytest.approx(3.0)


async def test_entry_removal_removes_the_document(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    entry_id = setup_integration.entry_id
    key = KEY.replace(ENTRY, entry_id)
    _fed(setup_integration.runtime_data.purchase_value_store)
    assert await hass.config_entries.async_unload(entry_id)
    assert key in hass_storage
    await async_remove_entry(hass, setup_integration)
    assert key not in hass_storage


# --- steering is unchanged (AC-6, AC-7) --------------------------------------

PKG = Path(ems_runner.__file__).parent
STEERING_FILES = (
    "backup_reserve.py",
    "execution.py",
    "dispatch.py",
    "ems_bridge.py",
    "alphaess_device.py",
)


def test_no_steering_module_reads_the_inventory() -> None:
    pattern = re.compile(r"purchase_value|charge_cost_inventory")
    offenders = [
        str(p.relative_to(PKG))
        for p in [
            *(PKG / n for n in STEERING_FILES),
            *(PKG / "ems" / "optimizer").rglob("*.py"),
            *(PKG / "ems" / "execution").rglob("*.py"),
        ]
        if p.exists() and pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@requires_solver
async def test_wildly_different_inventory_leaves_plan_and_writes_identical(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
    from custom_components.alpha_ems_manager.ems_plan_view import (
        build_plan_view,
    )

    from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem
    from .test_backup_reserve_writer import FakeHub, _writer

    async def one_run(store) -> tuple[list, dict]:
        hub = FakeHub()
        writer = _writer(hub)
        problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
        view = build_plan_view(solve_plan(problem), problem, START)
        coord = SimpleNamespace(
            control_mode=CONTROL_MODE_ACTIVE,
            config=SimpleNamespace(
                control_execution_enabled=True,
                hold_value_worthy=False,
                allow_grid_charging=True,
            ),
            _outage_gate_open=lambda: False,
            _record_hold_gate_decision=lambda *a, **k: None,
            lp_plan_view=lambda: view,
            _read_soc_percent=lambda: 55.5,
            _reserve_percent_now=lambda: 20.0,
            backup_reserve=writer,
            purchase_value_store=store,
        )
        out = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)(START)
        await writer.async_step(
            now=time.monotonic(),
            day="d0",
            now_iso="2026-12-20T12:00:00+00:00",
            option_on=True,
            hub_set=True,
            reserve_pct=20.0,
            cutoff_pct=10.0,
            outage_suspected=False,
            financial_target=out.get("financial_target"),
            financial_until=out.get("financial_until"),
            soc_pct=out.get("soc_pct"),
        )
        return list(hub.writes), {
            "out": {k: v for k, v in out.items() if k != "financial_until"},
            "plan": repr(view),
        }

    cheap = await _restart(hass)
    cheap.feed_quarter(Q0, 100.0, 0.0, 0.0001, 0.0, 1.0, None)
    dear = await _restart(hass, "entry2")
    dear.feed_quarter(Q0, 1.0, 0.0, 999.0, 0.0, 1.0, None)
    writes_none, plan_none = await one_run(None)
    writes_cheap, plan_cheap = await one_run(cheap)
    writes_dear, plan_dear = await one_run(dear)
    assert writes_none, "the recorded write sequence must be non-empty"
    assert writes_none == writes_cheap == writes_dear
    assert plan_none == plan_cheap == plan_dear


# --- two-bucket persistence (storage version 2) --------------------------------


def _v2_doc(**over: Any) -> dict[str, Any]:
    data = {
        "grid": {
            "kwh_dc": 3.0,
            "value_eur": 0.9,
            "unknown_reason": None,
            "shortfall_kwh": 0.0,
        },
        "pv": {"kwh_dc": 1.5},
        "missed_export_eur": 0.12,
        "missed_export_unknown_reason": None,
        "last_quarter": Q0,
        "soc_kwh": 4.5,
    }
    data.update(over)
    return {"version": 2, "minor_version": 1, "key": KEY, "data": data}


async def test_bucket_state_round_trips_through_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = _v2_doc()
    store = await _restart(hass)
    before = store.buckets
    assert before.grid.kwh_dc == 3.0 and before.pv_kwh_dc == 1.5
    assert before.missed_export_eur == 0.12
    store._mark_dirty()
    await store.async_flush()
    assert hass_storage[KEY]["version"] == 2
    assert hass_storage[KEY]["data"] == _v2_doc()["data"]
    after = (await _restart(hass)).buckets
    assert after == before


async def test_v1_single_bucket_migrates_to_grid_with_empty_pv(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = json.loads(json.dumps(FROZEN_V1))
    store = await _restart(hass)
    assert not store.read_only
    buckets = store.buckets
    assert buckets.grid.kwh_dc == 4.0 and buckets.grid.value_eur == 0.8
    assert buckets.pv_kwh_dc == 0.0
    assert buckets.missed_export_unknown_reason == "migrated_single_bucket"
    from custom_components.alpha_ems_manager.ems.insight.battery_inventory_buckets import (  # noqa: E501
        missed_export_value_eur,
    )

    assert missed_export_value_eur(buckets).value is None
    assert store.last_quarter == Q0
    # Saved back in the new shape; a second restart sees the same state.
    store._mark_dirty()
    await store.async_flush()
    assert hass_storage[KEY]["version"] == 2
    assert hass_storage[KEY]["data"]["missed_export_eur"] is None
    assert (await _restart(hass)).buckets == buckets


async def test_v1_unknown_state_and_shortfall_survive_the_migration(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = json.loads(json.dumps(FROZEN_V1))
    doc["data"]["unknown_reason"] = "unknown_price"
    doc["data"]["shortfall_kwh"] = 0.25
    hass_storage[KEY] = doc
    store = await _restart(hass)
    assert store.state.unknown_reason == "unknown_price"
    assert store.state.shortfall_kwh == 0.25


async def test_newer_than_v2_is_refused_and_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = _v2_doc()
    doc["version"] = 3
    hass_storage[KEY] = json.loads(json.dumps(doc))
    store = await _restart(hass)
    assert store.read_only and store.buckets.pv_kwh_dc == 0.0
    store.feed_quarter(Q0, 1.0, 0.0, 0.3, 0.1, 1.0, None)
    await store.async_flush()
    assert hass_storage[KEY] == doc


async def test_malformed_v2_bucket_data_is_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = _v2_doc(pv={"kwh_dc": -1.0})
    assert (await _restart(hass)).read_only
    hass_storage[KEY] = _v2_doc(missed_export_eur=None)
    assert (await _restart(hass)).read_only


async def _rollover(
    hass: HomeAssistant, hass_storage: dict[str, Any], start: datetime
) -> None:
    hass_storage[KEY] = _v2_doc(
        last_quarter=(start - timedelta(minutes=15)).astimezone(UTC).isoformat()
    )
    store = await _restart(hass)
    before = store.buckets
    for i in range(2):
        q = (start + timedelta(minutes=15 * i)).astimezone(UTC).isoformat()
        assert store.feed_quarter(q, 1.0, 0.0, 0.30, 0.10, 1.0, 5.0)
    await store.async_flush()
    after = (await _restart(hass)).buckets
    assert after == store.buckets
    # Grid cost basis grew by the booked kWh at their price; nothing reset.
    assert after.grid.kwh_dc == pytest.approx(before.grid.kwh_dc + 2.0)
    assert after.grid.value_eur == pytest.approx(before.grid.value_eur + 0.6)
    assert after.pv_kwh_dc == before.pv_kwh_dc == 1.5
    assert after.missed_export_eur == before.missed_export_eur == 0.12


async def test_day_rollover_keeps_the_buckets_and_cost_basis(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    await _rollover(hass, hass_storage, datetime(2027, 3, 10, 23, 45, tzinfo=TZ))


async def test_month_rollover_keeps_the_buckets_and_cost_basis(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    await _rollover(hass, hass_storage, datetime(2027, 3, 31, 23, 45, tzinfo=TZ))
