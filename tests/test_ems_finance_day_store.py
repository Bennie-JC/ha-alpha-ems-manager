"""FinanceDayStore: sealed rows, restart, upgrade, retention, wiring."""

from __future__ import annotations

import copy
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight import day_history
from custom_components.alpha_ems_manager.ems_finance_day_store import FinanceDayStore
from custom_components.alpha_ems_manager.ems_runtime import missed as missed_mod

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.finance_days"


def _row(day: str, cost: float = 1.0) -> dict[str, Any]:
    return day_history.encode_row(
        day_history.build_day_row(day, "1.0.0", None, None, "", cost, 0.1, 0.5, None)
    )


async def _restart(hass: HomeAssistant) -> FinanceDayStore:
    store = FinanceDayStore(hass, ENTRY)
    await store.async_load()
    return store


async def test_finance_rows_survive_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    rows = {f"2026-06-{d:02d}": _row(f"2026-06-{d:02d}", d) for d in range(1, 6)}
    for day, row in rows.items():
        assert store.put_row(day, row)
    await store.async_flush()
    assert KEY in hass_storage
    again = await _restart(hass)
    assert again.days() == sorted(rows)
    assert {d: again.get_row(d) for d in rows} == rows


async def test_load_basis_offset_survives_flush_and_restart(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    row = {**_row("2026-06-01", 1), "load_basis_offset_eur": 0.07}
    assert store.put_row("2026-06-01", row)
    await store.async_flush()
    again = await _restart(hass)
    assert again.get_row("2026-06-01")["load_basis_offset_eur"] == 0.07


async def test_meter_basis_diff_survives_restart_and_completes_once(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    row = {
        **_row("2026-06-01", 1),
        "meter_basis_diff_kwh": 0.96,
        "meter_basis_diff_eur": 0.24,
        "meter_basis_source": "counters",
        "meter_basis_day_reason": None,
    }
    assert store.put_row("2026-06-01", row)
    old = _row("2026-06-02", 1)  # an old row without the new fields
    assert store.put_row("2026-06-02", old)
    await store.async_flush()
    again = await _restart(hass)
    assert again.get_row("2026-06-02").get("meter_basis_source") is None
    got = again.get_row("2026-06-01")
    assert got["meter_basis_source"] == "counters"
    assert got["meter_basis_diff_kwh"] == 0.96
    assert got["meter_basis_diff_eur"] == 0.24
    from custom_components.alpha_ems_manager.ems_finance_day_store import _LATE_FIELDS

    assert "meter_basis_diff_kwh" in _LATE_FIELDS
    assert "meter_basis_diff_eur" in _LATE_FIELDS
    assert "meter_basis_source" in _LATE_FIELDS
    assert "meter_basis_day_reason" in _LATE_FIELDS


async def test_battery_standby_survives_restart_and_is_a_late_field(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager.ems_finance_day_store import _LATE_FIELDS

    store = await _restart(hass)
    row = {
        **_row("2026-06-01", 1),
        "battery_standby_kwh": 0.02,
        "battery_standby_eur": 0.006,
        "battery_standby_negative_net_kwh": -0.5,
        "battery_standby_unknown_quarters": 48,
        "battery_standby_unknown_kwh": 2.37,
        "battery_standby_unknown_reason": "no_flow_data",
    }
    assert store.put_row("2026-06-01", row)
    await store.async_flush()
    got = (await _restart(hass)).get_row("2026-06-01")
    assert got["battery_standby_kwh"] == 0.02
    assert got["battery_standby_eur"] == 0.006
    assert "battery_standby_kwh" in _LATE_FIELDS
    assert "battery_standby_eur" in _LATE_FIELDS
    assert got["battery_standby_negative_net_kwh"] == -0.5
    assert got["battery_standby_unknown_quarters"] == 48
    assert got["battery_standby_unknown_kwh"] == 2.37
    assert got["battery_standby_unknown_reason"] == "no_flow_data"
    for name in (
        "battery_standby_negative_net_kwh",
        "battery_standby_unknown_quarters",
        "battery_standby_unknown_kwh",
        "battery_standby_unknown_reason",
    ):
        assert name in _LATE_FIELDS


async def test_finance_rows_survive_schema_upgrade(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    old = _row("2026-06-01")
    del old["efficiency_source"]  # newest optional field, absent in old files
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": old}},
    }
    store = await _restart(hass)
    assert not store.read_only
    assert store.get_row("2026-06-01") == old
    decoded = day_history.decode_row(store.get_row("2026-06-01") or {})
    assert decoded is not None and decoded.planned_net_cost_eur == 1.0


def _details_row(day: str, cost: float = 1.0) -> dict[str, Any]:
    return {
        **_row(day, cost),
        "cycle_count": 2,
        "cycle_charged_kwh": 5.0,
        "cycle_net_yield_eur": 0.7,
        "cycle_details": [{"n": 1}, {"n": 2}],
    }


def _days(n: int) -> list[str]:
    start = date(2025, 1, 1)
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


async def test_finance_rows_older_than_400_days_are_kept(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    days = _days(450)
    for day in days:
        assert store.put_row(day, _row(day))
    assert store.days() == days
    assert store.get_row(days[0]) == _row(days[0])
    # An old date is accepted too, and its financial fields stay as given.
    old = "2020-01-01"
    assert store.put_row(old, _row(old, 3.0))
    assert store.get_row(old)["planned_net_cost_eur"] == 3.0
    await store.async_flush()
    assert old in (await _restart(hass)).days()


async def test_old_rows_are_compacted_at_load_and_put_row(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    days = _days(401)  # newest 2026-02-06; cutoff = newest - 399 days
    for day in days[:2]:
        assert store.put_row(day, _details_row(day))
    assert store.get_row(days[0])["cycle_details"] is not None
    assert store.put_row(days[-1], _details_row(days[-1]))  # put_row compacts
    old, edge, new = (store.get_row(d) for d in (days[0], days[1], days[-1]))
    assert old["cycle_details"] is None
    assert old["cycle_count"] == 2 and old["cycle_charged_kwh"] == 5.0
    assert old["cycle_net_yield_eur"] == 0.7
    assert old["planned_net_cost_eur"] == _row(days[0])["planned_net_cost_eur"]
    assert edge["cycle_details"] is not None  # exactly on the cutoff: kept
    assert new["cycle_details"] == [{"n": 1}, {"n": 2}]
    # A document written before compaction existed is compacted at load.
    hass_storage[KEY] = {
        "version": 2,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {d: _details_row(d) for d in (days[0], days[-1])}},
    }
    loaded = await _restart(hass)
    assert loaded.get_row(days[0])["cycle_details"] is None
    assert loaded.get_row(days[0])["cycle_count"] == 2
    assert loaded.get_row(days[-1])["cycle_details"] is not None


async def test_compaction_is_idempotent(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    days = _days(450)
    hass_storage[KEY] = {
        "version": 2,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {d: _details_row(d) for d in days}},
    }
    store = await _restart(hass)
    assert store._dirty  # compaction at load changed rows
    before = {d: store.get_row(d) for d in store.days()}
    await store.async_flush()
    assert not store._dirty
    store._prune()
    assert not store._dirty
    again = await _restart(hass)
    assert not again._dirty
    assert {d: again.get_row(d) for d in again.days()} == before


async def test_800_days_survive_reload(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    days = _days(800)
    for day in days:
        assert store.put_row(day, _details_row(day))
    await store.async_flush()
    again = await _restart(hass)
    assert again.days() == days
    assert len(again.rows()) == 800


async def test_sealed_row_not_replaced(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.put_row("2026-06-01", _row("2026-06-01", 1.0))
    assert store.put_row("2026-06-01", _row("2026-06-01", 1.0))  # identical: no-op
    assert not store.put_row("2026-06-01", _row("2026-06-01", 9.0))
    assert store.ignored == 1
    row = store.get_row("2026-06-01")
    assert row is not None and row["planned_net_cost_eur"] == 1.0


async def test_finance_store_unknown_version_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = {
        "version": 7,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": {"date": "2026-06-01", "future": 1}}},
    }
    hass_storage[KEY] = dict(doc)
    store = await _restart(hass)
    assert store.read_only
    assert not store.put_row("2026-06-02", _row("2026-06-02"))
    await store.async_flush()
    assert hass_storage[KEY] == doc


async def test_finance_store_malformed_is_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"not-a-date": {}}},
    }
    store = await _restart(hass)
    assert store.read_only and store.days() == []


def _fake_coordinator(
    day: date,
    store: FinanceDayStore | None,
    *,
    with_sources: bool = True,
    window: Any = None,
) -> Any:
    iso = day.isoformat()
    sections = (
        {
            "evaluation": {
                "realised_cost_eur": {"value": 2.0, "label": "derived"},
                "baseline_cost_eur": {"value": 3.0, "label": "derived"},
                "regret_eur": {"value": 0.5, "label": "derived"},
                "hindsight_cost_eur": {"value": 1.5, "label": "derived"},
            },
            "regret": {"steps": {"issued": {"value": 1.75, "label": "model"}}},
        }
        if with_sources
        else None
    )
    sealed = SimpleNamespace(
        date=iso,
        import_saving_eur=1.0,
        export_gain_eur=0.5,
        wear_eur=-0.4,
        soc_adjust_eur=0.1,
        total_eur=1.2,
        throughput_dc_kwh=10.0,
    )
    return SimpleNamespace(
        finance_day_store=store,
        evidence_store=SimpleNamespace(get_day=lambda d: sections),
        _no_battery_cost=lambda r, d, lim: (None, "no_prices"),
        _no_solar_no_battery_cost=lambda r, d, lim: (None, "no_prices"),
        _conversion_loss=lambda r, d, lim: (0.5, 0.15),
        _day_realized_window=lambda r, d, lim, ac_load=False: window,
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(
                sealed_days=lambda: (sealed,) if with_sources else ()
            )
        ),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        integration_version="9.9.9",
    )


async def test_seal_row_real_settlement_assumptions_shape(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import ems_bridge as bridge

    monkeypatch.setattr(
        bridge,
        "resolve_coordinator_efficiency",
        lambda _c: SimpleNamespace(value_pct=88.0, source="learned"),
    )
    monkeypatch.setattr(
        bridge,
        "resolved_wear_dc",
        lambda _c, apply_raise=None: SimpleNamespace(
            eur_per_dc_kwh=0.03, source="option"
        ),
    )
    day = date(2026, 6, 1)
    store = await _restart(hass)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store), day, None, None
    )
    row = store.get_row("2026-06-01")
    assert row is not None
    assert row["efficiency_source"] == "learned"


async def test_seal_row_input_sources(hass: HomeAssistant, monkeypatch: Any) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(
        mod,
        "settlement_assumptions",
        lambda _c: {"efficiency_source": "learned", "wear_source": "option"},
    )
    day = date(2026, 6, 1)
    store = await _restart(hass)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store), day, None, None
    )
    row = store.get_row("2026-06-01")
    assert row is not None
    assert row["planned_net_cost_eur"] == 1.75  # issued step of the regret ladder
    assert row["wear_eur"] == 0.4
    assert row["cycles"] == 0.5  # 10 kWh over 2 * 10 kWh
    assert row["actual_net_cost_eur"] == 2.0 and row["missed_eur"] == 0.5
    assert row["hindsight_cost_eur"] == 1.5  # through the real seal call site
    assert row["efficiency_source"] == "learned"
    assert row["version"] == "9.9.9"
    # Information line and sum check of the sealed LP day (1.5 - 0.4 + 0.1 = 1.2).
    assert row["conversion_loss_eur"] == 0.15
    assert row["cash_saving_eur"] == 1.5 and row["stored_value_eur"] == 0.1
    assert row["net_result_eur"] == 1.2
    assert row["sum_check"] == "ok"
    assert abs(row["sum_check_diff_eur"]) < 1e-9

    # Missing sources give None plus a reason, never 0.
    other = date(2026, 6, 2)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store, with_sources=False), other, None, None
    )
    row = store.get_row("2026-06-02")
    assert row is not None
    for name in ("planned_net_cost_eur", "wear_eur", "cycles", "actual_net_cost_eur"):
        assert row[name] is None
        assert row["reasons"][name]
    # No regret section: a named reason, not the generic one.
    assert row["reasons"]["planned_net_cost_eur"] == "regret_not_stored"


async def test_sealed_net_result_and_actual_net_cost_are_each_others_negative(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """``actual_net_cost_eur`` is the negative of a net return: -net_result_eur."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.ems.insight import daily_evaluation as de
    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        StepFlow,
        net_return,
    )
    from custom_components.alpha_ems_manager.ems.insight.missed import MissedReport

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    rate, wear_rate = 0.12, 0.05
    start = datetime(2026, 6, 1, tzinfo=UTC)
    flows = [
        StepFlow(start, 1.0, 1.0, 0.0, 0.0, 0.0, 2.0, 5.0, discharge_dc_kwh=0.0),
        StepFlow(start, 1.0, 3.0, 0.0, 1.0, 0.0, 1.0, 3.5, discharge_dc_kwh=1.5),
    ]
    prices = [(0.10, 0.04), (0.30, 0.05)]
    net = net_return(flows, prices, wear_rate, 3.0, rate)
    assert net.wear_eur < 0 and net.soc_adjust_eur != 0
    report = MissedReport(
        perfect_eur=net.total_eur + 1.0,
        realised_eur=net.total_eur,
        lost_eur=1.0,
        lp_objective_eur=0.0,
        end_soc_actual_kwh=3.5,
        end_soc_perfect_kwh=3.5,
        bound_label="near-upper-bound",
    )
    record = de.build_record(report, None, None, 2)
    assert record["realised_cost_eur"]["value"] == -report.realised_eur

    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    sealed = coord.ems_shadow.net_return.sealed_days()[0]
    sealed.total_eur = net.total_eur
    sealed.stored_value_rate_eur_kwh = rate
    sealed.import_saving_eur = net.import_saving_eur
    sealed.export_gain_eur = net.export_gain_eur
    sealed.wear_eur = net.wear_eur
    sealed.soc_adjust_eur = net.soc_adjust_eur
    coord.evidence_store = SimpleNamespace(
        get_day=lambda d: {"evaluation": record, "regret": {}}
    )
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row is not None
    assert row["stored_value_rate_eur_kwh"] == rate
    assert row["net_result_eur"] == pytest.approx(net.total_eur)
    assert row["actual_net_cost_eur"] == pytest.approx(-row["net_result_eur"], abs=0.01)


async def test_seal_row_keeps_sealed_wear_rate(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    # The live resolver reports another rate; the row keeps the sealed one.
    monkeypatch.setattr(
        mod,
        "settlement_assumptions",
        lambda _c: {"wear_rate_eur_per_dc_kwh": 0.0477, "wear_source": "fallback"},
    )
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    sealed = coord.ems_shadow.net_return.sealed_days()[0]
    sealed.wear_rate_eur_per_dc_kwh = 0.0211
    sealed.wear_inputs = {"cpy_known": True}
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row["wear_rate_eur_per_dc_kwh"] == 0.0211
    assert row["wear_cpy_known"] is True
    assert row["wear_eur"] == 0.4

    # A sealed day without the new attributes (older object) stores None.
    other = date(2026, 6, 2)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store), other, None, None
    )
    old = store.get_row("2026-06-02")
    assert old["wear_rate_eur_per_dc_kwh"] is None and old["wear_cpy_known"] is None


async def test_seal_row_carries_soc_endpoints_and_rate(hass: HomeAssistant) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    sealed = coord.ems_shadow.net_return.sealed_days()[0]
    sealed.soc_start_kwh, sealed.soc_end_kwh = 2.0, 6.5
    sealed.stored_value_rate_eur_kwh = 0.12
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row["soc_start_kwh"] == 2.0 and row["soc_end_kwh"] == 6.5
    assert row["stored_value_rate_eur_kwh"] == 0.12

    # An older sealed day (no attributes) stores None, never 0.
    other = date(2026, 6, 2)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store), other, None, None
    )
    old = store.get_row("2026-06-02")
    assert old["soc_start_kwh"] is None and old["soc_end_kwh"] is None
    assert old["stored_value_rate_eur_kwh"] is None


async def test_seal_row_boiler_settlement_coverage(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """A frozen plan, a measured series and prices give coverage on the seal path.

    Seal order finding: the plan series is frozen on the day record before the
    seal reads it, so the order is already correct (test only).
    """
    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.diagnostics import _boiler_settlement_7d

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    prices = [0.2] * 96
    record = SimpleNamespace(
        interval_count=96,
        role_kwh={"boiler": [0.5] * 96},
        boiler_planned_kwh=[0.25] * 96,
    )
    coord = _fake_coordinator(day, store)
    coord._prices_for_day = lambda _d, count: (prices[:count], prices[:count], "s")
    AlphaEmsCoordinator._seal_finance_row(coord, day, record, None)
    item = store.get_row("2026-06-01")["boiler_settlement"]
    assert item["coverage"] == 1.0 and "reason" not in item
    block = _boiler_settlement_7d(SimpleNamespace(finance_day_store=store))
    assert block["days_with_coverage"] >= 1
    assert block["reasons"] == {} and block["last_reason"] is None
    assert block["planned_kwh_avg"] == pytest.approx(24.0)

    # The same seal without a plan stores the reason, never a coverage.
    other = date(2026, 6, 2)
    record.boiler_planned_kwh = None
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator_with_prices(other, store, prices), other, record, None
    )
    stored = store.get_row("2026-06-02")["boiler_settlement"]
    assert stored == {"coverage": None, "reason": "no_plan"}
    block = _boiler_settlement_7d(SimpleNamespace(finance_day_store=store))
    assert block["days_with_coverage"] == 1
    assert block["reasons"] == {"no_plan": 1} and block["last_reason"] == "no_plan"


def _fake_coordinator_with_prices(day: date, store: Any, prices: list[float]) -> Any:
    coord = _fake_coordinator(day, store)
    coord._prices_for_day = lambda _d, count: (prices[:count], prices[:count], "s")
    return coord


async def test_seal_row_carries_end_inventory_comparison(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    sealed = coord.ems_shadow.net_return.sealed_days()[0]
    sealed.soc_start_kwh, sealed.soc_end_kwh = 2.0, 6.5
    sealed.stored_value_rate_eur_kwh = 0.1
    evaluation = coord.evidence_store.get_day(day.isoformat())["evaluation"]
    evaluation["end_soc_kwh"] = {
        "realised": {"value": 6.0, "label": "derived"},
        "hindsight": {"value": 4.0, "label": "model"},
        "baseline": {"value": 3.0, "label": "model"},
    }
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row["soc_end_kwh"] == 6.5
    assert row["end_soc_hindsight_kwh"] == 4.0
    assert row["end_inventory_gap_kwh"] == pytest.approx(2.5)
    assert row["end_inventory_unequal"] is True
    assert row["missed_eur"] == 0.5
    assert row["regret_equal_inventory_eur"] == pytest.approx(0.5 - 0.5 * 0.1)
    assert "realised_end_soc_kwh" not in row


async def test_seal_row_gets_regime_and_source_at_the_call_site(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store = await _restart(hass)
    for day, regime in (
        (date(2026, 12, 31), "netting_2026"),
        (date(2027, 1, 1), "post_netting_2027"),
    ):
        coord = _fake_coordinator(day, store)
        AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
        row = store.get_row(day.isoformat())
        assert row["regime"] == regime
        assert row["data_source"] == "sealed"


async def test_day_close_seals_row_dst(hass: HomeAssistant, monkeypatch: Any) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store = await _restart(hass)
    for day in (date(2026, 3, 29), date(2026, 10, 25)):  # 23 h and 25 h days
        coord = _fake_coordinator(day, store)
        AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
        AlphaEmsCoordinator._seal_finance_row(
            coord, day, None, None
        )  # sealed again: no change
        assert store.get_row(day.isoformat()) is not None
    assert store.days() == ["2026-03-29", "2026-10-25"]
    assert store.ignored == 0


async def test_seal_row_failure_never_raises(hass: HomeAssistant) -> None:
    day = date(2026, 6, 1)
    coord = _fake_coordinator(day, await _restart(hass))
    coord.evidence_store = SimpleNamespace(get_day=MagicMock(side_effect=OSError))
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    AlphaEmsCoordinator._seal_finance_row(
        SimpleNamespace(), day, None, None
    )  # not attached


async def test_shutdown_flushes_finance_despite_failures() -> None:
    order: list[str] = []
    finance = SimpleNamespace(
        async_flush=AsyncMock(side_effect=lambda: order.append("finance"))
    )
    coord = SimpleNamespace(
        _cancel_arm_observation=MagicMock(),
        _capture_open_integration=MagicMock(),
        store=SimpleNamespace(async_save_now=AsyncMock()),
        runtime_store=SimpleNamespace(async_flush=AsyncMock(side_effect=OSError)),
        evidence_store=SimpleNamespace(async_flush=AsyncMock(side_effect=OSError)),
        history=SimpleNamespace(async_save_now=AsyncMock(side_effect=order.append)),
        finance_day_store=finance,
        plan_execution_hold_store=None,
    )
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    assert order[0] == "finance"
    coord.history.async_save_now.assert_awaited_once()

    # A failing finance flush does not stop the history flush.
    finance.async_flush = AsyncMock(side_effect=OSError)
    coord.history.async_save_now.reset_mock()
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    coord.history.async_save_now.assert_awaited_once()


async def test_finance_flushed_on_ha_stop(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    store = setup_integration.runtime_data.finance_day_store
    assert store.put_row("2026-06-01", _row("2026-06-01"))
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    key = KEY.replace(ENTRY, setup_integration.entry_id)
    assert "2026-06-01" in hass_storage[key]["data"]["days"]


async def test_finance_flushed_on_unload(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    store = setup_integration.runtime_data.finance_day_store
    assert store.put_row("2026-06-01", _row("2026-06-01"))
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert (
        "2026-06-01"
        in hass_storage[KEY.replace(ENTRY, setup_integration.entry_id)]["data"]["days"]
    )


async def test_entry_removal_removes_finance_store(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    entry_id = setup_integration.entry_id
    key = KEY.replace(ENTRY, entry_id)
    store = setup_integration.runtime_data.finance_day_store
    store.put_row("2026-06-01", _row("2026-06-01"))
    assert await hass.config_entries.async_unload(entry_id)
    assert key in hass_storage
    await async_remove_entry(hass, setup_integration)
    assert key not in hass_storage


def _open_row(day: str) -> dict[str, Any]:
    return day_history.encode_row(
        day_history.build_day_row(day, "1.0.0", None, 4.0, "", 1.0, 0.1, 0.5, None)
    )


_EVAL = {
    "actual_net_cost_eur": 2.0,
    "plain_self_consumption_cost_eur": 3.0,
    "missed_eur": 0.5,
    "hindsight_cost_eur": 1.25,
}


async def test_complete_row_fills_open_figures_and_keeps_the_rest(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    before = _open_row("2026-06-01")
    store.put_row("2026-06-01", before)
    assert store.complete_row("2026-06-01", _EVAL, {}) is True
    row = store.get_row("2026-06-01")
    for name, value in _EVAL.items():
        assert row[name] == value
        assert name not in row["reasons"]
    for name in (
        "cost_without_battery_eur",
        "planned_net_cost_eur",
        "wear_eur",
        "cycles",
        "version",
        "efficiency_source",
    ):
        assert row[name] == before[name]
    await store.async_flush()
    assert (await _restart(hass)).get_row("2026-06-01") == row


async def test_complete_row_never_overwrites_a_value(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    first = _open_row("2026-06-01")
    first["actual_net_cost_eur"] = 9.0
    first["reasons"].pop("actual_net_cost_eur", None)
    store.put_row("2026-06-01", first)
    assert store.complete_row("2026-06-01", _EVAL, {}) is True
    row = store.get_row("2026-06-01")
    assert row["actual_net_cost_eur"] == 9.0
    assert row["missed_eur"] == 0.5
    assert store.complete_row("2026-06-01", _EVAL, {}) is False


async def test_complete_row_leaves_unknown_day_readonly_and_unusable_values(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    store.put_row("2026-06-01", _open_row("2026-06-01"))
    assert store.complete_row("2026-06-02", _EVAL, {}) is False
    none_values = dict.fromkeys(_EVAL)
    assert store.complete_row("2026-06-01", none_values, {}) is False
    assert store.complete_row("2026-06-01", {"missed_eur": float("nan")}, {}) is False
    row = store.get_row("2026-06-01")
    assert row["actual_net_cost_eur"] is None
    assert row["reasons"]["actual_net_cost_eur"] == "no_evaluation"
    store._read_only = True
    assert store.complete_row("2026-06-01", _EVAL, {}) is False
    assert store.get_row("2026-06-01")["missed_eur"] is None


async def test_complete_extra_fields_fills_only_absent_values(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    store.put_row("2026-06-01", _open_row("2026-06-01"))
    fields = {
        "priced_quarters": 90,
        "expected_quarters": 96,
        "price_source": "capture",
        "tariff": "sup:con",
        "actual_net_cost_eur": 99.0,  # not an extra field: never written
    }
    assert store.complete_extra_fields(
        "2026-06-01", fields, {"priced_quarters": "partial_coverage"}
    )
    row = store.get_row("2026-06-01")
    assert row["priced_quarters"] == 90 and row["tariff"] == "sup:con"
    assert row["reasons"]["priced_quarters"] == "partial_coverage"
    assert row["actual_net_cost_eur"] is None
    # Never overwrites an existing value; nothing changed -> False.
    again = {**fields, "priced_quarters": 96, "price_source": "other"}
    assert store.complete_extra_fields("2026-06-01", again) is False
    assert store.get_row("2026-06-01") == row


async def test_complete_extra_fields_unknown_day_unusable_and_read_only(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    store.put_row("2026-06-01", _open_row("2026-06-01"))
    assert store.complete_extra_fields("2026-06-02", {"tariff": "a:b"}) is False
    bad = {"priced_quarters": float("nan"), "tariff": "", "price_source": True}
    assert store.complete_extra_fields("2026-06-01", bad) is False
    store._read_only = True
    assert store.complete_extra_fields("2026-06-01", {"tariff": "a:b"}) is False
    assert store.get_row("2026-06-01")["tariff"] is None


async def test_seal_stores_the_rolling_missed_shadow(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """The close came first: sealing the row through the coordinator fills it."""
    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FinanceDay,
        encode_row,
    )

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store = await _restart(hass)
    for back, value in ((1, 1.0), (6, 2.0), (7, 4.0)):
        iso = (date(2026, 6, 1) - timedelta(days=back)).isoformat()
        store.put_row(iso, encode_row(FinanceDay(date=iso, missed_eur=value)))
    day = date(2026, 6, 1)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store), day, None, None
    )
    row = store.get_row(day.isoformat())
    assert row["missed_eur"] == 0.5
    shadow = row["shadow_missed"]["7d"]
    assert shadow["netting_2026"] == {"eur": 3.5, "days": 3}
    assert row["shadow_missed"]["30d"]["netting_2026"] == {"eur": 7.5, "days": 4}


WEAR_DAY = "2026-06-10"
WEAR_VALUES = {
    "wear_eur": 0.5,
    "cycles": 0.8,
    "wear_rate_eur_per_dc_kwh": 0.05,
    "wear_cpy_known": True,
    "cash_saving_eur": 2.0,
    "stored_value_eur": 0.5,
    "net_result_eur": 2.0,
}


def _sealed_row() -> dict[str, Any]:
    """A sealed row whose wear fields and LP components are still open."""
    return day_history.encode_row(
        day_history.build_day_row(WEAR_DAY, "1.0.0", None, None, "", 1.0, None, None)
    )


async def _wear_store(hass: HomeAssistant) -> tuple[FinanceDayStore, dict[str, Any]]:
    store = await _restart(hass)
    original = _sealed_row()
    assert store.put_row(WEAR_DAY, original)
    return store, original


async def test_complete_wear_fields_fills_open_fields(hass: HomeAssistant) -> None:
    store, _ = await _wear_store(hass)
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES) is True
    row = store.get_row(WEAR_DAY)
    assert row is not None
    for name, value in WEAR_VALUES.items():
        assert row[name] == value


async def test_complete_wear_fields_never_overwrites_and_is_idempotent(
    hass: HomeAssistant,
) -> None:
    store, _ = await _wear_store(hass)
    assert store.complete_wear_fields(WEAR_DAY, {"wear_eur": 0.5})
    assert not store.complete_wear_fields(WEAR_DAY, {"wear_eur": 9.0})
    row = store.get_row(WEAR_DAY)
    assert row is not None and row["wear_eur"] == 0.5
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    after = store.get_row(WEAR_DAY)
    assert after is not None and after["wear_eur"] == 0.5
    assert not store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    assert store.get_row(WEAR_DAY) == after


async def test_complete_wear_fields_rejects_unusable_input(
    hass: HomeAssistant,
) -> None:
    store, original = await _wear_store(hass)
    bad = {
        "wear_eur": float("nan"),
        "cycles": float("inf"),
        "wear_rate_eur_per_dc_kwh": True,
        "cash_saving_eur": "1.0",
        "wear_cpy_known": 1,
    }
    assert not store.complete_wear_fields(WEAR_DAY, bad)
    assert store.get_row(WEAR_DAY) == original
    assert not store.complete_wear_fields("2026-06-11", WEAR_VALUES)
    store._read_only = True
    assert not store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    assert store.get_row(WEAR_DAY) == original


async def test_complete_wear_fields_recomputes_sum_check(
    hass: HomeAssistant,
) -> None:
    store, _ = await _wear_store(hass)
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    row = store.get_row(WEAR_DAY)
    assert row is not None
    assert row["sum_check"] == "ok"
    assert row["sum_check_diff_eur"] == 0.0
    for name in (*WEAR_VALUES, "sum_check"):
        assert name not in row["reasons"]

    failed, _ = await _wear_store(hass)
    assert failed.complete_wear_fields(WEAR_DAY, {**WEAR_VALUES, "net_result_eur": 5.0})
    row = failed.get_row(WEAR_DAY)
    assert row is not None
    assert row["sum_check"] == "failed"
    assert row["sum_check_diff_eur"] == -3.0
    assert row["reasons"]["sum_check"] == "sum_check_failed"


async def test_complete_wear_fields_recompute_uses_both_routes(
    hass: HomeAssistant,
) -> None:
    store, _ = await _wear_store(hass)
    row = store._days[WEAR_DAY]
    # Route 1 is consistent (the plain WEAR_VALUES row); only the stored
    # no-battery cost, gap and loss fields drift apart.
    row.update(
        cost_without_battery_eur=10.0,
        actual_net_cost_eur=8.0,
        baseline_gap_eur=0.3 + 5.0,
    )
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    row = store.get_row(WEAR_DAY)
    assert row is not None
    assert row["sum_check"] == "failed"
    assert row["reasons"]["sum_check"] == "sum_check_failed"


async def test_complete_wear_fields_recompute_new_row_route_two(
    hass: HomeAssistant,
) -> None:
    store, _ = await _wear_store(hass)
    row = store._days[WEAR_DAY]
    row.update(
        actual_net_cost_eur=8.0,
        baseline_gap_eur=None,
        delta_basis_gap_eur=2.0 + 8.0 + 5.0,  # cash_saving 2.0 once completed
    )
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    row = store.get_row(WEAR_DAY)
    assert row is not None
    assert row["sum_check"] == "failed"
    assert row["sum_check_diff_eur"] == pytest.approx(5.0)


async def test_put_row_of_the_sealed_row_is_a_noop_after_completion(
    hass: HomeAssistant,
) -> None:
    for net in (2.0, 5.0):  # sum_check "ok" and "failed"
        store, original = await _wear_store(hass)
        assert store.complete_wear_fields(
            WEAR_DAY, {**WEAR_VALUES, "net_result_eur": net}
        )
        assert store.put_row(WEAR_DAY, original) is True
        assert store.ignored == 0
        row = store.get_row(WEAR_DAY)
        assert row is not None and row["wear_eur"] == 0.5


async def test_put_row_with_other_difference_after_completion_is_refused(
    hass: HomeAssistant,
) -> None:
    store, original = await _wear_store(hass)
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    assert store.put_row(WEAR_DAY, {**original, "planned_net_cost_eur": 99.0}) is False
    assert store.ignored == 1


_WEAR_NAMES = ("wear_eur", "cycles", "wear_rate_eur_per_dc_kwh", "wear_cpy_known")


def _late_sealed(day: date, wear_eur: float | None = -0.4) -> Any:
    return SimpleNamespace(
        date=day.isoformat(),
        import_saving_eur=1.0,
        export_gain_eur=0.5,
        wear_eur=wear_eur,
        soc_adjust_eur=0.1,
        total_eur=1.2,
        throughput_dc_kwh=10.0,
        wear_rate_eur_per_dc_kwh=0.0211,
        wear_inputs={"cpy_known": True},
    )


async def test_wear_completed_after_net_return_seals(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """Row sealed first (no sealed day yet), then net_return seals: completed."""
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    days: list[Any] = []
    coord.ems_shadow.net_return.sealed_days = lambda: tuple(days)
    coord._complete_finance_wear_fields = lambda: (
        AlphaEmsCoordinator._complete_finance_wear_fields(coord)
    )
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert all(row[n] is None for n in _WEAR_NAMES)
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 0  # no source
    assert all(store.get_row("2026-06-01")[n] is None for n in _WEAR_NAMES)

    days.append(_late_sealed(day))
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 1
    row = store.get_row("2026-06-01")
    sealed = days[0]
    assert row["wear_eur"] == -sealed.wear_eur == 0.4
    assert row["cycles"] == 0.5
    assert row["wear_rate_eur_per_dc_kwh"] == sealed.wear_rate_eur_per_dc_kwh
    assert row["wear_cpy_known"] is True
    assert row["sum_check"] == "ok"

    # Idempotent: nothing changes, nothing counted as ignored.
    before = store.get_row("2026-06-01")
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 0
    assert store.get_row("2026-06-01") == before
    assert store.ignored == 0


async def test_soc_fields_completed_after_net_return_seals(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """Row sealed before the LP day: the SoC endpoints and rate arrive later."""
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    days: list[Any] = []
    coord.ems_shadow.net_return.sealed_days = lambda: tuple(days)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    names = ("soc_start_kwh", "soc_end_kwh", "stored_value_rate_eur_kwh")
    assert all(store.get_row("2026-06-01")[n] is None for n in names)

    sealed = _late_sealed(day)
    sealed.soc_start_kwh, sealed.soc_end_kwh = 3.0, 4.0
    sealed.stored_value_rate_eur_kwh = 0.1  # 0.1 == soc_adjust_eur of the fake
    days.append(sealed)
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 1
    row = store.get_row("2026-06-01")
    assert (row["soc_start_kwh"], row["soc_end_kwh"]) == (3.0, 4.0)
    assert row["stored_value_rate_eur_kwh"] == 0.1
    assert row["stored_value_eur"] == 0.1


async def test_wear_backfill_existing_rows_and_no_source(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    has, lacks = date(2026, 6, 1), date(2026, 6, 2)
    for d in (has, lacks):
        assert store.put_row(d.isoformat(), _row(d.isoformat()))
        store._days[d.isoformat()].update(dict.fromkeys(_WEAR_NAMES))
        store._days[d.isoformat()]["reasons"] = {"wear_eur": "no_input"}
    coord = _fake_coordinator(has, store)
    coord.ems_shadow.net_return.sealed_days = lambda: (_late_sealed(has),)
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 1
    assert store.get_row("2026-06-01")["wear_eur"] == 0.4
    other = store.get_row("2026-06-02")
    assert other["wear_eur"] is None and other["reasons"]["wear_eur"] == "no_input"


async def test_wear_completion_lp_components_when_wear_none(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    coord.ems_shadow.net_return.sealed_days = lambda: (_late_sealed(day, None),)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row["wear_eur"] is None
    assert row["cash_saving_eur"] == 1.5 and row["net_result_eur"] == 1.2
    assert row["stored_value_eur"] == 0.1


async def test_wear_completion_failure_never_raises(hass: HomeAssistant) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    store.put_row("2026-06-01", _row("2026-06-01"))
    coord = _fake_coordinator(day, store)
    coord.ems_shadow.net_return.sealed_days = MagicMock(side_effect=OSError)
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 0
    assert AlphaEmsCoordinator._complete_finance_wear_fields(SimpleNamespace()) == 0


def test_refresh_completes_wear_after_feed_net_return() -> None:
    import inspect

    src = inspect.getsource(AlphaEmsCoordinator._async_update_data)
    seal = src.index("self.async_seal_finalizable_days(")
    feed = src.index("self.ems_shadow.feed_net_return(")
    done = src.index("self._complete_finance_wear_fields()")
    assert seal < feed < done


async def test_complete_row_backfills_hindsight_of_an_old_row(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    old = _open_row("2026-06-01")
    del old["hindsight_cost_eur"]
    old["schema"] = 1
    store.put_row("2026-06-01", old)
    assert store.complete_row("2026-06-01", {"hindsight_cost_eur": 1.25}, {}) is True
    assert store.get_row("2026-06-01")["hindsight_cost_eur"] == 1.25


async def test_seal_row_stores_fault_causes(hass: HomeAssistant) -> None:
    day = date(2026, 6, 3)
    store = await _restart(hass)
    fake = _fake_coordinator(day, store)
    sections = fake.evidence_store.get_day(day.isoformat())
    sections["regret"].update(
        {"split": "computed", "quarters": {"10:00": {"execution": 0.5}}}
    )
    sections["execution"] = {
        "quarters": {
            "10:00": {"execution_gap": "not_commanded"},
            "10:15": {"execution_gap": None},
        }
    }
    AlphaEmsCoordinator._seal_finance_row(fake, day, None, None)
    row = store.get_row("2026-06-03")
    assert row is not None and row["fault_causes"] == {"not_commanded": 0.5}

    other = date(2026, 6, 4)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store, with_sources=False), other, None, None
    )
    row = store.get_row("2026-06-04")
    assert row is not None and row["fault_causes"] == {}
    assert row["reasons"]["fault_causes"] == "split_unavailable"


def _revaluation_coordinator(store: Any, sealed: list[Any]) -> Any:
    return SimpleNamespace(
        finance_day_store=store,
        evidence_store=None,
        _no_battery_cost=lambda r, d, lim: (None, "no_prices"),
        _no_solar_no_battery_cost=lambda r, d, lim: (None, "no_prices"),
        _conversion_loss=lambda r, d, lim: (0.5, 0.15),
        _day_realized_window=lambda r, d, lim, ac_load=False: None,
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(sealed_days=lambda: tuple(sealed))
        ),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        integration_version="9.9.9",
    )


def _sealed_day(iso: str, start: Any, end: Any, rate: Any) -> Any:
    return SimpleNamespace(
        date=iso,
        import_saving_eur=1.0,
        export_gain_eur=0.5,
        wear_eur=-0.4,
        soc_adjust_eur=0.1,
        total_eur=1.2,
        throughput_dc_kwh=10.0,
        soc_start_kwh=start,
        soc_end_kwh=end,
        stored_value_rate_eur_kwh=rate,
    )


async def test_seal_row_price_revaluation_telescopes(hass: HomeAssistant) -> None:
    """r0 0.20, r1 0.25, r2 0.18; SoC 4 -> 6 -> 5: sum = 5*0.18 - 4*0.20."""
    store = await _restart(hass)
    sealed = [
        _sealed_day("2026-06-01", 4.0, 6.0, 0.25),
        _sealed_day("2026-06-02", 6.0, 5.0, 0.18),
        _sealed_day("2026-05-31", 3.0, 4.0, 0.20),
    ]
    coord = _revaluation_coordinator(store, sealed)
    for d in (date(2026, 6, 1), date(2026, 6, 2)):
        AlphaEmsCoordinator._seal_finance_row(coord, d, None, None)
    rows = [store.get_row("2026-06-01"), store.get_row("2026-06-02")]
    assert rows[0]["price_revaluation_eur"] == pytest.approx(0.2)
    assert rows[1]["price_revaluation_eur"] == pytest.approx(-0.42)
    stored = 4.0 * 0 + (6.0 - 4.0) * 0.25 + (5.0 - 6.0) * 0.18
    total = stored + sum(r["price_revaluation_eur"] for r in rows)
    assert total == pytest.approx(5 * 0.18 - 4 * 0.20, abs=0.01)
    assert rows[0]["net_result_eur"] == 1.2  # unchanged


async def test_seal_row_price_revaluation_none_without_previous_rate(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    sealed = [
        _sealed_day("2026-06-01", 4.0, 6.0, 0.25),  # no day before it
        _sealed_day("2026-06-03", 4.0, 6.0, 0.25),  # gap: 06-02 missing
        _sealed_day("2026-06-05", 4.0, 6.0, 0.25),
        _sealed_day("2026-06-04", 4.0, 6.0, None),  # pre-P-1708 day
        _sealed_day("2026-06-06", None, 6.0, 0.25),  # no opening SoC
        _sealed_day("2026-06-07", 4.0, 6.0, None),
    ]
    coord = _revaluation_coordinator(store, sealed)
    for iso in ("2026-06-01", "2026-06-03", "2026-06-05", "2026-06-07", "2026-06-06"):
        AlphaEmsCoordinator._seal_finance_row(
            coord, date.fromisoformat(iso), None, None
        )
        assert store.get_row(iso)["price_revaluation_eur"] is None, iso


async def test_complete_wear_fields_fills_delta_basis_gap(
    hass: HomeAssistant,
) -> None:
    """The gap is derived once cash_saving_eur arrives; the legacy field stays."""
    store = await _restart(hass)
    sealed = _sealed_row()
    sealed["actual_net_cost_eur"] = 2.0
    sealed["cost_without_battery_eur"] = 4.5
    assert sealed["delta_basis_gap_eur"] is None
    assert sealed["baseline_gap_eur"] is None
    assert store.put_row(WEAR_DAY, sealed)
    assert store.complete_wear_fields(WEAR_DAY, WEAR_VALUES) is True
    row = store.get_row(WEAR_DAY)
    assert row is not None
    # cash 2.0 + actual 2.0 = 4.0; the legacy field is never written again
    assert row["delta_basis_gap_eur"] == pytest.approx(4.0)
    assert row["baseline_gap_eur"] is None
    # No inputs on that row: the gap stays unknown.
    legacy = _sealed_row()
    legacy.pop("delta_basis_gap_eur")
    legacy.pop("baseline_gap_eur")
    other = "2026-06-02"
    assert store.put_row(other, legacy)
    assert store.complete_wear_fields(other, WEAR_VALUES) is True
    assert store.get_row(other).get("delta_basis_gap_eur") is None
    assert store.get_row(other).get("baseline_gap_eur") is None


async def test_complete_wear_fields_keeps_a_stored_legacy_baseline_gap(
    hass: HomeAssistant,
) -> None:
    """A row that holds the legacy gap keeps it and does not gain the new one."""
    store = await _restart(hass)
    sealed = _sealed_row()
    sealed["actual_net_cost_eur"] = 2.0
    sealed["cost_without_battery_eur"] = 4.5
    sealed["baseline_gap_eur"] = -9.27
    assert store.put_row(WEAR_DAY, sealed)
    store.complete_wear_fields(WEAR_DAY, WEAR_VALUES)
    row = store.get_row(WEAR_DAY)
    assert row is not None
    assert row["baseline_gap_eur"] == -9.27
    assert row["delta_basis_gap_eur"] is None


async def test_legacy_row_without_boiler_fields_is_untouched(
    hass: HomeAssistant,
) -> None:
    """A row sealed before the boiler fields loads unchanged; a later put of the
    same day with boiler values is refused and does not rewrite it."""
    store = await _restart(hass)
    legacy = {k: v for k, v in _row("2026-12-01").items() if "boiler" not in k}
    assert store.put_row("2026-12-01", legacy)
    before = dict(store.get_row("2026-12-01"))
    later = {**legacy, "boiler_kwh": 2.0, "boiler_cost_eur": 0.4}
    later["boiler_flat_cost_eur"] = 0.5
    assert store.put_row("2026-12-01", later) is False
    assert store.get_row("2026-12-01") == before
    assert "boiler_kwh" not in store.get_row("2026-12-01")


FLOWS = {
    "import_kwh": 3.0,
    "export_kwh": 1.0,
    "load_kwh": 9.0,
    "pv_kwh": 7.0,
    "charge_dc_kwh": 2.0,
    "discharge_dc_kwh": 1.5,
}


async def test_new_flow_fields_are_none_on_a_legacy_row(hass: HomeAssistant) -> None:
    legacy = _row("2026-06-01")
    for name in day_history.FLOW_FIELDS:
        legacy.pop(name)
    store = await _restart(hass)
    assert store.put_row("2026-06-01", legacy)
    decoded = day_history.decode_row(store.get_row("2026-06-01") or {})
    assert decoded is not None
    assert all(getattr(decoded, name) is None for name in day_history.FLOW_FIELDS)
    fresh = day_history.decode_row(_row("2026-06-02"))
    assert fresh is not None and fresh.complete == decoded.complete
    assert fresh.planned_net_cost_eur == decoded.planned_net_cost_eur


async def test_late_completion_fills_the_flows_from_the_sealed_day(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    store = await _restart(hass)
    assert store.put_row(
        WEAR_DAY,
        day_history.encode_row(
            day_history.build_day_row(
                WEAR_DAY, "1.0.0", None, None, "", 1.0, None, None, flows={}
            )
        ),
    )
    row = store.get_row(WEAR_DAY)
    assert row is not None and all(row[n] is None for n in FLOWS)
    assert row["reasons"]["import_kwh"] == "no_input"
    sealed = SimpleNamespace(
        date=WEAR_DAY,
        import_saving_eur=1.0,
        export_gain_eur=0.5,
        wear_eur=-0.4,
        soc_adjust_eur=0.1,
        total_eur=1.2,
        throughput_dc_kwh=10.0,
        **FLOWS,
    )
    fake = SimpleNamespace(
        finance_day_store=store,
        ems_shadow=SimpleNamespace(
            net_return=SimpleNamespace(sealed_days=lambda: (sealed,))
        ),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
    )
    assert AlphaEmsCoordinator._complete_finance_wear_fields(fake) == 1
    done = store.get_row(WEAR_DAY)
    assert done is not None
    for name, value in FLOWS.items():
        assert done[name] == value
        assert name not in done["reasons"]
    # ev, loss are not in the sealed day: they stay open; nothing is overwritten.
    assert done["ev_kwh"] is None
    store.put_row(WEAR_DAY, {**done, "import_kwh": 99.0})
    assert store.get_row(WEAR_DAY)["import_kwh"] == 3.0
    assert tuple(FLOWS) == mod.DAY_FLOW_FIELDS


async def test_late_completion_adds_the_idle_residuals(
    hass: HomeAssistant,
) -> None:
    """A row sealed without flows gets both residuals once the flows arrive."""
    store = await _restart(hass)
    assert store.put_row(
        WEAR_DAY,
        day_history.encode_row(
            day_history.build_day_row(
                WEAR_DAY,
                "1.0.0",
                None,
                None,
                "",
                1.0,
                0.006,
                None,
                cash_saving_eur=-0.30,
                conversion_loss_eur=0.003,
                battery_standby_eur=0.1,
                meter_basis_diff_kwh=0.5,
                flows={},
            )
        ),
    )
    row = store.get_row(WEAR_DAY)
    assert row is not None and row["idle_residual_eur"] is None
    assert row["reasons"]["idle_residual_kwh"] == "no_input"
    flows = {
        "import_kwh": 6.753,
        "export_kwh": 0.0,
        "load_kwh": 10.0,
        "pv_kwh": 4.0,
        "charge_dc_kwh": 0.07,
        "discharge_dc_kwh": 0.28,
        "conversion_loss_kwh": 0.003,
    }
    assert store.complete_extra_fields(WEAR_DAY, flows)
    done = store.get_row(WEAR_DAY)
    assert done is not None
    assert done["idle_residual_eur"] == pytest.approx(0.191, abs=1e-6)
    assert done["idle_residual_kwh"] == pytest.approx(0.46, abs=1e-6)
    assert "idle_residual_eur" not in done["reasons"]
    assert "idle_residual_kwh" not in done["reasons"]


async def test_late_completion_without_the_lines_stays_raw_with_codes(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    assert store.put_row(
        WEAR_DAY,
        day_history.encode_row(
            day_history.build_day_row(
                WEAR_DAY,
                "1.0.0",
                None,
                None,
                "",
                1.0,
                0.006,
                None,
                cash_saving_eur=-0.30,
                conversion_loss_eur=0.003,
                flows={},
            )
        ),
    )
    flows = {
        "import_kwh": 6.753,
        "export_kwh": 0.0,
        "load_kwh": 10.0,
        "pv_kwh": 4.0,
        "charge_dc_kwh": 0.07,
        "discharge_dc_kwh": 0.28,
        "conversion_loss_kwh": 0.003,
    }
    assert store.complete_extra_fields(WEAR_DAY, flows)
    done = store.get_row(WEAR_DAY)
    assert done is not None
    assert done["idle_residual_eur"] == pytest.approx(0.291, abs=1e-6)
    assert done["idle_residual_kwh"] == pytest.approx(0.96, abs=1e-6)
    assert done["reasons"]["idle_residual_eur"] == "standby_not_netted"
    assert done["reasons"]["idle_residual_kwh"] == "meter_diff_not_netted"


async def test_late_completion_leaves_a_busy_day_without_residuals(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    assert store.put_row(
        WEAR_DAY,
        day_history.encode_row(
            day_history.build_day_row(
                WEAR_DAY,
                "1.0.0",
                None,
                None,
                "",
                1.0,
                0.006,
                None,
                cash_saving_eur=-0.30,
                conversion_loss_eur=0.003,
                flows={},
            )
        ),
    )
    busy = {"import_kwh": 6.0, "export_kwh": 0.0, "load_kwh": 10.0, "pv_kwh": 4.0}
    busy.update(charge_dc_kwh=2.0, discharge_dc_kwh=2.0, conversion_loss_kwh=0.1)
    assert store.complete_extra_fields(WEAR_DAY, busy)
    done = store.get_row(WEAR_DAY)
    assert done is not None and done["idle_residual_eur"] is None
    assert done["reasons"]["idle_residual_eur"] == "not_idle_day"


async def test_flow_fields_keep_unknown_future_keys_through_save(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    row = {**_row("2026-06-01"), **FLOWS, "future_key": {"a": 1}}
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": row}},
    }
    store = await _restart(hass)
    assert not store.read_only
    store.put_row("2026-06-02", _row("2026-06-02"))
    await store.async_flush()
    saved = hass_storage[KEY]["data"]["days"]["2026-06-01"]
    assert saved["future_key"] == {"a": 1} and saved["import_kwh"] == 3.0


def _discharge_coordinator(day: date, store: FinanceDayStore, **sealed_extra: Any):
    coord = _fake_coordinator(day, store)
    sealed = coord.ems_shadow.net_return.sealed_days()[0]
    sealed.wear_rate_eur_per_dc_kwh = 0.1
    sealed.discharge_dc_kwh = 4.0
    for name, value in sealed_extra.items():
        setattr(sealed, name, value)
    return coord


async def test_seal_row_writes_discharge_value_wear_and_saving(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _discharge_coordinator(day, store, discharge_value_eur=1.5)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row is not None
    assert row["discharge_value_eur"] == 1.5
    assert row["discharge_wear_eur"] == pytest.approx(0.4)
    assert row["discharge_saving_eur"] == pytest.approx(1.1)
    # Information only: net_result_eur and the sum check are unchanged.
    assert row["net_result_eur"] == 1.2 and row["sum_check"] == "ok"

    await store.async_flush()
    again = await _restart(hass)
    back = again.get_row("2026-06-01")
    assert back["discharge_value_eur"] == 1.5
    assert back["discharge_saving_eur"] == pytest.approx(1.1)
    decoded = day_history.decode_row(back)
    assert decoded.discharge_saving_eur == pytest.approx(1.1)


async def test_seal_row_discharge_unknown_is_none_with_reason(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    AlphaEmsCoordinator._seal_finance_row(
        _discharge_coordinator(day, store, discharge_dc_kwh=None), day, None, None
    )
    row = store.get_row("2026-06-01")
    for name in ("discharge_value_eur", "discharge_wear_eur", "discharge_saving_eur"):
        assert row[name] is None
        assert row["reasons"][name] == "no_input"
    # Value known, wear rate unknown: value kept, wear and saving stay open.
    other = date(2026, 6, 2)
    coord = _discharge_coordinator(
        other, store, discharge_value_eur=2.0, wear_rate_eur_per_dc_kwh=None
    )
    AlphaEmsCoordinator._seal_finance_row(coord, other, None, None)
    row = store.get_row("2026-06-02")
    assert row["discharge_value_eur"] == 2.0
    assert row["discharge_wear_eur"] is None and row["discharge_saving_eur"] is None


async def test_discharge_fields_complete_late_once(hass: HomeAssistant) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store, with_sources=False)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    assert store.get_row("2026-06-01")["discharge_value_eur"] is None
    late = _discharge_coordinator(day, store, discharge_value_eur=1.5)
    assert AlphaEmsCoordinator._complete_finance_wear_fields(late) == 1
    row = store.get_row("2026-06-01")
    assert row["discharge_value_eur"] == 1.5
    assert row["discharge_saving_eur"] == pytest.approx(1.1)
    assert "discharge_value_eur" not in row["reasons"]


async def test_old_row_without_discharge_fields_decodes_as_none(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    old = _row("2026-06-01")
    for name in ("discharge_value_eur", "discharge_wear_eur", "discharge_saving_eur"):
        old.pop(name)
    assert store.put_row("2026-06-01", old)
    decoded = day_history.decode_row(store.get_row("2026-06-01"))
    assert decoded is not None
    assert decoded.discharge_value_eur is None
    assert decoded.discharge_saving_eur is None
    assert decoded.complete == day_history.decode_row(_row("2026-06-01")).complete


_CYCLE = {
    "cycle_count": 1,
    "cycle_charged_kwh": 2.0,
    "cycle_discharged_kwh": 1.5,
    "cycle_net_yield_eur": None,
    "cycle_details": [{"start": "s", "end": "e", "net_yield_eur": None}],
    "cycle_carry": None,
}


async def test_settled_cycle_survives_restart(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    row = day_history.encode_row(
        day_history.build_day_row(
            "2026-06-01", "1", None, None, "", 1.0, 0.1, 0.5, None, cycle_fields=_CYCLE
        )
    )
    assert store.put_row("2026-06-01", row)
    await store.async_flush()
    got = day_history.decode_row((await _restart(hass)).get_row("2026-06-01") or {})
    assert got is not None
    assert got.cycle_count == 1 and got.cycle_discharged_kwh == 1.5
    assert got.cycle_details == _CYCLE["cycle_details"]


async def test_previous_version_migrates_with_cycle_fields_none(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.const import FINANCE_DAY_STORAGE_VERSION

    assert FINANCE_DAY_STORAGE_VERSION == 3
    old = _row("2026-06-01")
    for name in day_history.CYCLE_FIELDS:
        del old[name]
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": old}},
    }
    store = await _restart(hass)
    assert not store.read_only
    row = store.get_row("2026-06-01") or {}
    for name in day_history.CYCLE_FIELDS:
        assert name in row and row[name] is None
    assert row["planned_net_cost_eur"] == old["planned_net_cost_eur"]


async def test_sealing_a_day_keeps_its_cycle_fields(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """AC-5: the real seal writes the day's cycles into the stored row."""
    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.ems.insight.cycle_detection import (
        CycleState,
    )

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    coord.battery_flow_meter = object()
    coord._cycle_state = CycleState()
    coord._cycles_by_day = {
        "2026-06-01": [
            {
                "start": "s",
                "end": "e",
                "charged_kwh": 2.0,
                "discharged_kwh": 1.5,
                "hold_hours": 0.5,
                "net_yield_eur": 0.12,
                "net_yield_reason": None,
            }
        ]
    }
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    await store.async_flush()
    got = day_history.decode_row((await _restart(hass)).get_row("2026-06-01") or {})
    assert got is not None
    assert got.cycle_count == 1
    assert got.cycle_discharged_kwh == 1.5
    assert got.cycle_net_yield_eur == 0.12
    assert got.cycle_details[0]["charged_kwh"] == 2.0


async def test_seal_row_carries_surplus_export_missed(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """The real seal call site stores the surplus-export summary on the row."""
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(
        mod,
        "settlement_assumptions",
        lambda _c: {"efficiency_source": "learned", "wear_source": "option"},
    )
    day = date(2026, 6, 1)
    n = 96
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    coord._prices_for_day = lambda d, c: ([0.30] * c, [0.05] * c, "x")
    coord.entry = SimpleNamespace(data={}, options={"boiler_power_max_kw": 3.0})
    coord.ev_sessions = []
    record = SimpleNamespace(
        interval_count=n,
        grid_export_at=lambda i: 1.0,
        boiler_planned_kwh=[0.4] * n,
        role_kwh={"boiler": [0.1] * n},
        ev=[0.0] * n,
    )
    AlphaEmsCoordinator._seal_finance_row(coord, day, record, None)
    row = store.get_row("2026-06-01")
    assert row is not None
    got = row["surplus_export_missed"]
    assert got["boiler_kwh"] == pytest.approx(0.3 * n)
    assert got["car_kwh"] == 0.0
    assert got["missed_eur"] == pytest.approx(0.3 * n * 0.25)
    assert row["net_result_eur"] == 1.2  # information only, no sum moved


def test_row_sealed_first_is_completed_later_without_a_stale_reason() -> None:
    store = FinanceDayStore.__new__(FinanceDayStore)
    store._days = {}
    store._dirty = False
    store._read_only = False
    store._ignored = 0
    store._store = SimpleNamespace(async_delay_save=lambda *a, **k: None)
    store.put_row(
        "2026-06-01",
        day_history.encode_row(
            day_history.build_day_row(
                date(2026, 6, 1),
                "v",
                None,
                1.0,
                "",
                None,
                0.1,
                0.5,
                plan_cost_reason="regret_not_stored",
            )
        ),
    )
    row = store.get_row("2026-06-01")
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"] == "regret_not_stored"
    assert store.complete_planned_cost("2026-06-01", 1.25) is True
    row = store.get_row("2026-06-01")
    assert row["planned_net_cost_eur"] == 1.25
    assert "planned_net_cost_eur" not in row["reasons"]


async def test_seal_with_raising_resolver_labels_unresolved(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """AC-1/AC-2: the swallowed resolver error used to seal a None source."""
    from custom_components.alpha_ems_manager import ems_bridge as bridge

    def boom(_c: Any) -> Any:
        raise RuntimeError("learned battery not ready")

    monkeypatch.setattr(bridge, "resolve_coordinator_efficiency", boom)
    monkeypatch.setattr(
        bridge,
        "resolved_wear_dc",
        lambda _c, apply_raise=None: SimpleNamespace(
            eur_per_dc_kwh=0.03, source="option"
        ),
    )
    day = date(2026, 6, 1)
    store = await _restart(hass)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store), day, None, None
    )
    row = store.get_row("2026-06-01")
    assert row is not None
    assert row["efficiency_source"] == "unresolved"


def _backfill_coord(day: date, store: Any, source: str, calls: list[int]) -> Any:
    coord = _fake_coordinator(day, store, with_sources=False)

    def resolve(_c: Any) -> Any:
        calls.append(1)
        return SimpleNamespace(value_pct=88.0, source=source)

    return coord, resolve


@pytest.mark.parametrize("source", ["last_trusted", "learned", "override"])
async def test_efficiency_source_backfilled_once(
    hass: HomeAssistant, monkeypatch: Any, source: str
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    calls: list[int] = []
    coord, resolve = _backfill_coord(day, store, source, calls)
    monkeypatch.setattr(mod, "resolve_coordinator_efficiency", resolve)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    assert store.get_row("2026-06-01")["efficiency_source"] is None

    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 1
    assert store.get_row("2026-06-01")["efficiency_source"] == f"backfill:{source}"
    before = store.get_row("2026-06-01")
    assert AlphaEmsCoordinator._complete_finance_wear_fields(coord) == 0
    assert store.get_row("2026-06-01") == before
    assert len(calls) == 1  # once per pass, not again for a labelled row


async def test_backfill_never_overwrites_and_default_stays_none(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store = await _restart(hass)
    d1, d2 = date(2026, 6, 1), date(2026, 6, 2)
    calls: list[int] = []
    coord, resolve = _backfill_coord(d1, store, "default", calls)
    monkeypatch.setattr(mod, "resolve_coordinator_efficiency", resolve)
    AlphaEmsCoordinator._seal_finance_row(coord, d1, None, None)
    monkeypatch.setattr(
        mod, "settlement_assumptions", lambda _c: {"efficiency_source": "learned"}
    )
    AlphaEmsCoordinator._seal_finance_row(coord, d2, None, None)

    AlphaEmsCoordinator._complete_finance_wear_fields(coord)
    row = store.get_row("2026-06-01")
    assert row["efficiency_source"] is None
    assert row["reasons"]["efficiency_source"] == "backfill_source_not_trusted:default"
    assert store.get_row("2026-06-02")["efficiency_source"] == "learned"
    # Non-backfill labels and an unusable label are refused by the store.
    assert not store.complete_efficiency_source("2026-06-01", "learned")
    assert not store.complete_efficiency_source("2026-06-01", "backfill:")
    assert not store.complete_efficiency_source("2026-06-02", "backfill:learned")
    assert store.get_row("2026-06-02")["efficiency_source"] == "learned"


async def test_backfill_resolver_failure_leaves_row_none(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store, with_sources=False)

    def boom(_c: Any) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr(mod, "resolve_coordinator_efficiency", boom)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    AlphaEmsCoordinator._complete_finance_wear_fields(coord)
    row = store.get_row("2026-06-01")
    assert row["efficiency_source"] is None
    assert row["reasons"]["efficiency_source"] == "efficiency_unresolved"


def test_expired_last_trusted_is_never_a_backfill_label() -> None:
    """AC-6: the resolver rejects a 31-day-old last_trusted (30 is still usable)."""
    from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
        LastTrusted,
        resolve_efficiency,
    )

    today = date(2026, 7, 1)
    for age, expected in ((30, "last_trusted"), (31, "default")):
        res = resolve_efficiency(
            90.0,
            None,
            None,
            None,
            windows_valid=None,
            last_trusted=LastTrusted(
                value_pct=88.0, confidence=0.9, day=today - timedelta(days=age)
            ),
            today=today,
        )
        assert res.source == expected, age


_V3_NAMES = (*day_history.BENEFIT_FIELDS, "regime", "data_source", "coverage")


async def test_finance_v2_document_migrates_to_v3(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    old = _row("2026-06-01")
    for name in day_history.BENEFIT_FIELDS:
        del old[name]
    del old["data_source"], old["coverage"], old["regime"]
    hass_storage[KEY] = {
        "version": 2,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": dict(old)}},
    }
    store = await _restart(hass)
    assert not store.read_only
    row = store.get_row("2026-06-01") or {}
    for name in _V3_NAMES:
        assert row[name] is None
    assert {k: v for k, v in row.items() if k not in _V3_NAMES} == old


async def test_finance_store_newer_than_v3_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = {
        "version": 4,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": {"date": "2026-06-01", "future": 1}}},
    }
    hass_storage[KEY] = dict(doc)
    store = await _restart(hass)
    assert store.read_only and store.days() == []
    assert not store.put_row("2026-06-02", _row("2026-06-02"))
    await store.async_flush()
    assert hass_storage[KEY] == doc


def test_new_euro_fields_none_with_reason() -> None:
    row = day_history.build_day_row("2026-06-01", "1.0.0", None, None, "", 1, 0.1, 0.5)
    for name in day_history.BENEFIT_FIELDS:
        assert getattr(row, name) is None
        assert row.reasons[name] == "no_input"
    assert row.data_source is None and row.coverage is None
    given = day_history.build_day_row(
        "2026-06-01",
        "1.0.0",
        None,
        None,
        "",
        1,
        0.1,
        0.5,
        pv_benefit_eur=0.0,
        export_revenue_eur=2.5,
    )
    assert given.pv_benefit_eur == 0.0 and given.export_revenue_eur == 2.5
    assert given.battery_benefit_eur is None
    assert "pv_benefit_eur" not in given.reasons
    back = day_history.decode_row(day_history.encode_row(given))
    assert back is not None and back.export_revenue_eur == 2.5


def _month_rows(store: FinanceDayStore, year: int, month: int, days: int) -> None:
    for d in range(1, days + 1):
        iso = f"{year}-{month:02d}-{d:02d}"
        assert store.put_row(iso, _row(iso, float(d)))


async def test_month_record_is_idempotent(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    _month_rows(store, 2026, 6, 30)
    assert store.rebuild_periods("2026-06")
    first = store.period_records()
    assert not store.rebuild_periods("2026-06")
    assert store.period_records() == first
    total = sum(store.get_row(d)["planned_net_cost_eur"] for d in store.days())
    assert first["months"]["2026-06"]["planned_net_cost_eur"] == pytest.approx(total)
    assert first["years"]["2026"] == {**first["years"]["2026"], "days": 30}


async def test_periods_absent_loads_empty(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    _month_rows(store, 2026, 6, 3)
    await store.async_flush()
    assert "periods" not in hass_storage[KEY]["data"]
    again = await _restart(hass)
    assert again.period_records() == {"months": {}, "years": {}}
    assert again.days() == store.days()
    hass_storage[KEY]["data"]["periods"] = {"months": [1], "years": {}}
    bad = await _restart(hass)
    assert bad.period_records() == {"months": {}, "years": {}}
    assert not bad.read_only


async def test_periods_survive_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.const import FINANCE_DAY_STORAGE_VERSION

    store = await _restart(hass)
    _month_rows(store, 2026, 6, 30)
    store.rebuild_periods("2026-06")
    await store.async_flush()
    assert hass_storage[KEY]["version"] == FINANCE_DAY_STORAGE_VERSION == 3
    again = await _restart(hass)
    assert again.period_records() == store.period_records()


def test_periods_key_keeps_version_3() -> None:
    from pathlib import Path

    from custom_components.alpha_ems_manager.const import FINANCE_DAY_STORAGE_VERSION

    assert FINANCE_DAY_STORAGE_VERSION == 3
    text = (Path(__file__).parents[1] / "docs/LEARNED_DATA_INVENTORY.md").read_text()
    assert "Additive key `periods`" in text and "no version 4" in text


async def test_restart_catch_up_builds_previous_month(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    _month_rows(store, 2026, 6, 29)  # the 30th was never sealed in time
    day = date(2026, 7, 1)
    AlphaEmsCoordinator._rebuild_finance_periods(store, day)
    assert store.period_records()["months"]["2026-06"]["days"] == 29
    # a month without any row is not invented
    assert "2026-07" not in store.period_records()["months"]


async def test_seal_rebuilds_month_on_last_day_and_replaces(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store = await _restart(hass)
    _month_rows(store, 2026, 6, 29)
    last = date(2026, 6, 30)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(last, store), last, None, None
    )
    records = store.period_records()
    assert records["months"]["2026-06"]["days"] == 30
    assert records["years"]["2026"]["days"] == 30
    # a mid-month seal builds nothing; repeating the last day changes nothing
    mid = date(2026, 7, 10)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(mid, store), mid, None, None
    )
    assert "2026-07" not in store.period_records()["months"]
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(last, store), last, None, None
    )
    assert store.period_records() == records


async def test_reference_cost_survives_flush_and_restart(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    built = day_history.build_day_row(
        date(2026, 6, 1),
        "1",
        {"realized": {}},
        no_battery_cost=2.0,
        no_battery_reason="",
        plan_cost=1.0,
        wear=0.1,
        cycles=0.5,
        no_solar_no_battery_cost=3.5,
    )
    assert store.put_row("2026-06-01", day_history.encode_row(built))
    await store.async_flush()
    again = await _restart(hass)
    assert again.get_row("2026-06-01")["cost_no_solar_no_battery_eur"] == 3.5
    decoded = day_history.decode_row(again.get_row("2026-06-01"))
    assert decoded.cost_no_solar_no_battery_eur == 3.5


def _export_record(count: int) -> Any:
    return SimpleNamespace(interval_count=count)


async def test_seal_row_stores_metered_export_revenue(hass: HomeAssistant) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    window = SimpleNamespace(intervals_priced=96, realized_export_revenue_eur=1.37)
    coord = _fake_coordinator(day, store, window=window)
    AlphaEmsCoordinator._seal_finance_row(coord, day, _export_record(96), None)
    assert store.get_row("2026-06-01")["export_revenue_eur"] == 1.37


async def test_seal_row_export_revenue_none_when_not_fully_priced(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 1)
    store = await _restart(hass)
    partial = SimpleNamespace(intervals_priced=90, realized_export_revenue_eur=1.0)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store, window=partial), day, _export_record(96), None
    )
    assert store.get_row("2026-06-01")["export_revenue_eur"] is None
    other = date(2026, 6, 2)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store, window=None), other, _export_record(96), None
    )
    assert store.get_row("2026-06-02")["export_revenue_eur"] is None


def _planned_row(reason: str, value: float | None = None) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.ems.insight import day_history

    return day_history.encode_row(
        day_history.build_day_row(
            date(2026, 6, 1),
            "v",
            None,
            1.0,
            "",
            value,
            0.1,
            0.5,
            plan_cost_reason=reason,
        )
    )


def _planned_store() -> Any:
    from types import SimpleNamespace

    store = FinanceDayStore.__new__(FinanceDayStore)
    store._days = {}
    store._dirty = False
    store._read_only = False
    store._ignored = 0
    store._store = SimpleNamespace(async_delay_save=lambda *a, **k: None)
    return store


def test_planned_cost_repair_reasons_need_the_repair_flag() -> None:
    store = _planned_store()
    store.put_row("2026-06-01", _planned_row("no_issued_plan"))
    assert store.complete_planned_cost("2026-06-01", None, "regret_not_stored") is False
    assert (
        store.complete_planned_cost("2026-06-01", None, "issued_coverage_below_min")
        is False
    )
    assert store.complete_planned_cost(
        "2026-06-01", None, "issued_coverage_below_min", repair=True
    )
    assert store.get_row("2026-06-01")["reasons"]["planned_net_cost_eur"] == (
        "issued_coverage_below_min"
    )
    assert store.complete_planned_cost("2026-06-01", float("nan"), repair=True) is False


def test_previous_planned_reason_is_kept_once_and_survives_the_round_trip() -> None:
    from custom_components.alpha_ems_manager.ems.insight import day_history

    store = _planned_store()
    store.put_row("2026-06-01", _planned_row("no_issued_plan"))
    assert store.note_previous_planned_reason("2026-06-01") is True
    assert store.complete_planned_cost("2026-06-01", 2.5, repair=True) is True
    assert store.note_previous_planned_reason("2026-06-01") is False
    row = store.get_row("2026-06-01")
    assert row["planned_net_cost_eur"] == 2.5
    assert row["reasons"] == {"planned_net_cost_eur_previous": "no_issued_plan"} | {
        k: v for k, v in row["reasons"].items() if k != "planned_net_cost_eur"
    }
    decoded = day_history.decode_row(row)
    assert decoded.reasons["planned_net_cost_eur_previous"] == "no_issued_plan"
    assert (
        day_history.encode_row(decoded)["reasons"]["planned_net_cost_eur_previous"]
        == "no_issued_plan"
    )


def test_previous_planned_reason_ignores_other_rows() -> None:
    store = _planned_store()
    store.put_row("2026-06-01", _planned_row("regret_not_stored"))
    assert store.note_previous_planned_reason("2026-06-01") is False
    assert store.note_previous_planned_reason("2026-06-09") is False


_ALLOC_SECTION = {
    "quarters": {
        "10:00": {
            "grid_charge_kwh": 1.0,
            "pv_charge_kwh": 0.5,
            "battery_to_grid_kwh": 0.25,
            "battery_to_house_kwh": 0.75,
            "reason": None,
        },
        "10:15": {
            "grid_charge_kwh": 2.0,
            "pv_charge_kwh": 0.0,
            "battery_to_grid_kwh": 0.0,
            "battery_to_house_kwh": 1.5,
            "reason": None,
        },
    }
}


async def _sealed_with_sections(hass, monkeypatch, sections):
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(
        mod,
        "settlement_assumptions",
        lambda _c: {"efficiency_source": "learned", "wear_source": "option"},
    )
    day = date(2026, 6, 1)
    store = await _restart(hass)
    coord = _fake_coordinator(day, store)
    base = coord.evidence_store.get_day
    coord.evidence_store = SimpleNamespace(
        get_day=lambda d: {**(base(d) or {}), **sections}
    )
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    row = store.get_row("2026-06-01")
    assert row is not None
    return store, row


async def test_seal_row_sums_the_day_allocation(  # AC-1 (sealing path)
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    _, row = await _sealed_with_sections(
        hass, monkeypatch, {"battery_allocation": _ALLOC_SECTION}
    )
    assert row["grid_charge_kwh"] == pytest.approx(3.0)
    assert row["pv_charge_kwh"] == pytest.approx(0.5)
    assert row["battery_to_grid_kwh"] == pytest.approx(0.25)
    assert row["battery_to_house_kwh"] == pytest.approx(2.25)
    assert row["allocation_quarters_recorded"] == 2


async def test_seal_row_without_allocation_names_reasons(  # AC-2 (sealing path)
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    _, row = await _sealed_with_sections(hass, monkeypatch, {})
    for name in day_history.ALLOCATION_FIELDS:
        assert row[name] is None, name
        assert row["reasons"][name] == "no_allocation", name
    assert row["allocation_quarters_recorded"] == 0


async def test_reconstructed_row_stays_none_after_repair(  # AC-4
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    row = day_history.encode_row(
        day_history.FinanceDay(date="2026-06-01", data_source="reconstructed")
    )
    assert store.put_row("2026-06-01", row)
    store.repair_flow_fields(
        "2026-06-01", dict.fromkeys(day_history.ALLOCATION_FIELDS, 5.0)
    )
    got = store.get_row("2026-06-01")
    assert got is not None
    for name in day_history.ALLOCATION_FIELDS:
        assert got.get(name) is None, name


async def test_open_month_and_year_are_computed_on_read(
    hass: HomeAssistant,
) -> None:
    """AC-1/AC-2: open records on read, stored ones closed, nothing persisted."""
    store = await _restart(hass)
    _month_rows(store, 2026, 5, 31)
    assert store.rebuild_periods("2026-05")
    _month_rows(store, 2026, 6, 3)
    store.schedule_save = lambda: pytest.fail("period_records must not save")
    store._dirty = False
    stored_before = copy.deepcopy(store._months), copy.deepcopy(store._years)
    records = store.period_records(date(2026, 6, 20))
    assert records["months"]["2026-05"]["status"] == "closed"
    assert records["months"]["2026-05"]["days"] == 31
    june = records["months"]["2026-06"]
    assert june["status"] == "open" and june["days"] == 3
    assert june["planned_net_cost_eur"] == pytest.approx(6.0)
    year = records["years"]["2026"]
    assert year["status"] == "open" and year["days"] == 34
    assert (store._months, store._years) == stored_before
    assert store._dirty is False


async def test_stored_current_month_stays_open_until_month_ends(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    _month_rows(store, 2026, 6, 30)
    assert store.rebuild_periods("2026-06")
    stored = copy.deepcopy(store._months["2026-06"])
    records = store.period_records(date(2026, 6, 30))
    assert records["months"]["2026-06"] == {**stored, "status": "open"}
    assert store.period_records(date(2026, 7, 1))["months"]["2026-06"]["status"] == (
        "closed"
    )
    assert "status" not in store._months["2026-06"]
    assert records["years"]["2026"]["status"] == "open"
    later = store.period_records(date(2027, 1, 2))["years"]
    assert later["2026"]["status"] == "closed" and "2027" not in later


async def test_december_open_on_29_12_closed_on_1_1_with_stored_record(
    hass: HomeAssistant,
) -> None:
    """AC-1/AC-3: a backfilled running month stays open; nothing is rewritten."""
    store = await _restart(hass)
    _month_rows(store, 2026, 12, 14)
    assert store.rebuild_periods("2026-12")
    stored = copy.deepcopy((store._months, store._years))
    store.schedule_save = lambda: pytest.fail("period_records must not save")
    on_29 = store.period_records(date(2026, 12, 29))
    assert on_29["months"]["2026-12"]["status"] == "open"
    assert on_29["years"]["2026"]["status"] == "open"
    on_1_1 = store.period_records(date(2027, 1, 1))
    assert on_1_1["months"]["2026-12"]["status"] == "closed"
    assert on_1_1["years"]["2026"]["status"] == "closed"
    assert (store._months, store._years) == stored


async def test_year_record_days_with_value_and_total(hass: HomeAssistant) -> None:
    """AC-2: gaps are visible as days_with_value against days_total."""
    store = await _restart(hass)
    _month_rows(store, 2026, 12, 14)
    assert store.rebuild_periods("2026-12")
    store._months["2026-12"]["unknown_days"] = 4
    year = store.period_records(date(2026, 12, 29))["years"]["2026"]
    assert year["days"] == 14
    assert year["days_with_value"] == 10
    assert year["days_total"] == 362  # 1 Jan .. 28 Dec
    past = store.period_records(date(2027, 3, 1))["years"]["2026"]
    assert past["days_total"] == 365
    assert day_history.build_year_records(store._months)["2026"]["days_total"] is None


async def test_period_record_plan_unchanged(hass: HomeAssistant) -> None:
    """AC-4: reading period records leaves a real solve_plan result untouched."""
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
    from custom_components.alpha_ems_manager.ems.optimizer import Problem
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    def _problem() -> Problem:
        return Problem(
            steps=4,
            step_h=1.0,
            import_price=[0.10, 0.40, 0.10, 0.40],
            export_price=[0.0] * 4,
            load_kwh=[1.0] * 4,
            pv_kwh=[0.0] * 4,
            battery=BatterySpec(
                capacity_kwh=10.0,
                min_soc_frac=0.0,
                max_soc_frac=1.0,
                bands=(EfficiencyBand(5.0, 0.9, 0.9),),
                wear_eur_per_dc_kwh=0.0,
            ),
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
        )

    before = solve_plan(_problem())
    store = await _restart(hass)
    _month_rows(store, 2026, 12, 14)
    assert store.rebuild_periods("2026-12")
    store.period_records(date(2026, 12, 29))
    assert solve_plan(_problem()) == before


async def test_export_revenue_reason_survives_put_row(hass: HomeAssistant) -> None:
    """A sealed row keeps the reason of its empty export revenue (AC-4)."""
    store = await _restart(hass)
    row = day_history.encode_row(
        day_history.build_day_row(
            "2026-06-01",
            "1.0.0",
            None,
            None,
            "",
            1.0,
            0.1,
            0.5,
            None,
            export_revenue_reason="no_prices",
        )
    )
    assert store.put_row("2026-06-01", row)
    # A later put of the same day (late fields only) must not drop the reason.
    store.put_row("2026-06-01", copy.deepcopy(row))
    await store.async_flush()
    again = await _restart(hass)
    got = again.get_row("2026-06-01")
    assert got is not None
    assert got["export_revenue_eur"] is None
    assert got["reasons"]["export_revenue_eur"] == "no_prices"


def _sealed_without_split(store: FinanceDayStore, day: date) -> Any:
    """Seal ``day`` while the regret split is still missing (``{}`` + reason)."""
    fake = _fake_coordinator(day, store)
    AlphaEmsCoordinator._seal_finance_row(fake, day, None, None)
    row = store.get_row(day.isoformat())
    assert row["fault_causes"] == {}
    assert row["reasons"]["fault_causes"] == "split_unavailable"
    return fake


def _add_split(coord: Any, day: date) -> None:
    sections = coord.evidence_store.get_day(day.isoformat())
    sections["regret"].update(
        {
            "split": "computed",
            "quarters": {"10:00": {"execution": 0.5}, "10:15": {"execution": -0.2}},
        }
    )
    sections["execution"] = {
        "quarters": {
            "10:00": {"execution_gap": "not_commanded"},
            "10:15": {"execution_gap": "hold_leak"},
            "10:30": {"execution_gap": None},
        }
    }


async def test_ac1_sealed_row_gets_fault_causes_once_the_split_exists(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 3)
    store = await _restart(hass)
    coord = _sealed_without_split(store, day)
    _add_split(coord, day)
    assert missed_mod.apply_fault_causes(coord, day) is True
    row = store.get_row("2026-06-03")
    assert row["fault_causes"] == {"not_commanded": 0.5, "hold_leak": -0.2}
    assert "fault_causes" not in row["reasons"]


async def test_ac2_non_empty_causes_are_never_overwritten(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 3)
    store = await _restart(hass)
    coord = _sealed_without_split(store, day)
    store._days["2026-06-03"]["fault_causes"] = {"not_executed": 1.0}
    _add_split(coord, day)
    assert missed_mod.apply_fault_causes(coord, day) is False
    assert store.get_row("2026-06-03")["fault_causes"] == {"not_executed": 1.0}
    assert store.complete_fault_causes("2026-06-03", {"hold_leak": 9.0}) is False


async def test_ac3_unavailable_split_leaves_the_row_unchanged(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 3)
    store = await _restart(hass)
    coord = _sealed_without_split(store, day)
    before = copy.deepcopy(store.get_row("2026-06-03"))
    assert missed_mod.apply_fault_causes(coord, day) is False
    coord.evidence_store = SimpleNamespace(get_day=lambda d: None)  # pruned
    assert missed_mod.apply_fault_causes(coord, day) is False
    assert store.get_row("2026-06-03") == before
    assert before["reasons"]["fault_causes"] == "split_unavailable"
    assert store.complete_fault_causes("2026-06-03", {}, "split_unavailable") is False


async def test_ac4_a_day_without_gap_codes_leaves_the_row_unchanged(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 3)
    store = await _restart(hass)
    coord = _sealed_without_split(store, day)
    sections = coord.evidence_store.get_day(day.isoformat())
    sections["regret"].update({"split": "computed", "quarters": {}})
    sections["execution"] = {"quarters": {"10:00": {"execution_gap": None}}}
    before = copy.deepcopy(store.get_row("2026-06-03"))
    assert missed_mod.apply_fault_causes(coord, day) is False
    assert store.get_row("2026-06-03") == before


async def test_ac5_both_orders_seal_before_regret_and_regret_before_seal(
    hass: HomeAssistant,
) -> None:
    # Seal first, regret later: the repair pass completes the row.
    day = date(2026, 6, 3)
    store = await _restart(hass)
    coord = _sealed_without_split(store, day)
    _add_split(coord, day)
    assert missed_mod.complete_finance_row(coord, day) is True
    assert store.get_row("2026-06-03")["fault_causes"] == {
        "not_commanded": 0.5,
        "hold_leak": -0.2,
    }
    assert "fault_causes" not in store.get_row("2026-06-03")["reasons"]

    # Regret first, seal later: the seal path itself writes the causes.
    other = date(2026, 6, 4)
    fake = _fake_coordinator(other, store)
    _add_split(fake, other)
    AlphaEmsCoordinator._seal_finance_row(fake, other, None, None)
    row = store.get_row("2026-06-04")
    assert row["fault_causes"] == {"not_commanded": 0.5, "hold_leak": -0.2}
    assert "fault_causes" not in row["reasons"]


async def test_seal_path_calls_apply_fault_causes_after_the_split(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """The seal path reaches ``apply_fault_causes`` (call-site pin)."""
    calls: list[str] = []
    real = missed_mod.apply_fault_causes
    monkeypatch.setattr(
        missed_mod,
        "apply_fault_causes",
        lambda c, d: (calls.append(d), real(c, d))[1],
    )
    day = date(2026, 6, 5)
    store = await _restart(hass)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(day, store), day, None, None
    )
    assert calls == ["2026-06-05"]


async def test_ac6_completed_causes_survive_save_and_load(
    hass: HomeAssistant,
) -> None:
    day = date(2026, 6, 3)
    store = await _restart(hass)
    coord = _sealed_without_split(store, day)
    _add_split(coord, day)
    assert missed_mod.apply_fault_causes(coord, day)
    # Unknown codes and non-finite values never get in.
    assert store.complete_fault_causes("2026-06-03", {"bogus": 1.0}) is False
    await store.async_flush()
    again = await _restart(hass)
    row = again.get_row("2026-06-03")
    assert row["fault_causes"] == {"not_commanded": 0.5, "hold_leak": -0.2}
    assert "fault_causes" not in row["reasons"]


async def test_complete_fault_causes_guards(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.complete_fault_causes("2026-06-09", {"hold_leak": 1.0}) is False
    store.put_row("2026-06-01", _row("2026-06-01"))
    store._days["2026-06-01"]["fault_causes"] = {}
    store._days["2026-06-01"]["reasons"] = {"fault_causes": "split_unavailable"}
    assert (
        store.complete_fault_causes("2026-06-01", {"hold_leak": float("nan")}) is False
    )
    store._read_only = True
    assert store.complete_fault_causes("2026-06-01", {"hold_leak": 1.0}) is False
    store._read_only = False
    assert store.complete_fault_causes("2026-06-01", {"hold_leak": 1.0}) is True
    assert store.get_row("2026-06-01")["fault_causes"] == {"hold_leak": 1.0}


def _overlay_entries():
    from custom_components.alpha_ems_manager.ems.insight import correction_overlay

    overlay, _ = correction_overlay.parse_entries(
        [
            {
                "day": "2026-06-01",
                "field": "demo_field",
                "corrected": 1.0,
                "original": 2.0,
                "basis": "calculated",
                "reason": "synthetic",
            }
        ]
    )
    return overlay


async def test_overlay_is_stored_apart_and_rows_stay_raw(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    assert store.put_row("2026-06-01", _row("2026-06-01", 1))
    raw_before = copy.deepcopy(store.get_row("2026-06-01"))
    assert store.set_overlay(_overlay_entries())
    await store.async_flush()
    doc = hass_storage[KEY]["data"]
    assert doc["overlay"][0]["field"] == "demo_field"
    assert "demo_field" not in doc["days"]["2026-06-01"]
    again = await _restart(hass)
    assert again.overlay == _overlay_entries()
    assert again.get_row("2026-06-01") == raw_before


async def test_document_without_overlay_key_upgrades_with_rows_unchanged(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    row = _row("2026-06-01", 1)
    hass_storage[KEY] = {
        "version": 3,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-01": copy.deepcopy(row)}},
    }
    store = await _restart(hass)
    assert store.overlay == {} and not store.read_only
    assert store.get_row("2026-06-01") == row
    store.set_overlay(_overlay_entries())
    await store.async_flush()
    assert hass_storage[KEY]["data"]["days"]["2026-06-01"] == row


async def test_unusable_overlay_key_is_ignored(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 3,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {}, "overlay": "garbage"},
    }
    store = await _restart(hass)
    assert store.overlay == {} and not store.read_only


async def test_shutdown_persists_loaded_overlay_through_finance_store() -> None:
    finance = SimpleNamespace(
        async_flush=AsyncMock(), set_overlay=MagicMock(return_value=True)
    )
    overlay = _overlay_entries()
    coord = SimpleNamespace(
        _cancel_arm_observation=MagicMock(),
        _capture_open_integration=MagicMock(),
        store=SimpleNamespace(async_save_now=AsyncMock()),
        runtime_store=SimpleNamespace(async_flush=AsyncMock()),
        evidence_store=SimpleNamespace(async_flush=AsyncMock()),
        history=SimpleNamespace(async_save_now=AsyncMock()),
        finance_day_store=finance,
        plan_execution_hold_store=None,
        correction_overlay=overlay,
    )
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    finance.set_overlay.assert_called_once_with(overlay)
    finance.async_flush.assert_awaited_once()
    # An empty overlay (no file) never overwrites a stored one.
    finance.set_overlay.reset_mock()
    coord.correction_overlay = {}
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    finance.set_overlay.assert_not_called()


async def test_setup_loads_overlay_in_background_missing_file_one_reason(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await hass.async_block_till_done()
    coordinator = setup_integration.runtime_data
    assert coordinator.correction_overlay == {}
    assert coordinator.correction_overlay_reasons == ["overlay_file_missing"]


async def test_seal_row_boiler_kwh_by_kind_through_the_seal(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """The seal stores the split from the tracker's windows; old days load None."""
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager import coordinator as mod
    from custom_components.alpha_ems_manager.diagnostics import _boiler_settlement_7d

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    start = dt_util.as_utc(dt_util.start_of_local_day(day))
    kwh = [0.0] * 96
    kwh[0], kwh[1] = 0.125, 0.5  # heat pump, element-level power
    kwh[8] = 0.5  # element-level power inside the legionella window
    record = SimpleNamespace(interval_count=96, role_kwh={"boiler": kwh})
    coord = _fake_coordinator_with_prices(day, store, [0.2] * 96)
    coord.legionella_tracker = SimpleNamespace(
        windows=[
            {
                "start": (start + timedelta(minutes=120)).isoformat(),
                "end": (start + timedelta(minutes=135)).isoformat(),
            }
        ]
    )
    AlphaEmsCoordinator._seal_finance_row(coord, day, record, None)
    row = store.get_row("2026-06-01")
    kinds = row["boiler_kwh_by_kind"]
    assert kinds["legionella"] == pytest.approx(0.5)
    assert kinds["heat_pump"] == pytest.approx(0.125)
    assert kinds["element"] == pytest.approx(0.5)
    assert sum(kinds.values()) == pytest.approx(row["boiler_kwh"])
    block = _boiler_settlement_7d(SimpleNamespace(finance_day_store=store))
    assert block["days"][-1]["kwh_by_kind"]["legionella"] == pytest.approx(0.5)

    # A day sealed without a boiler series stores None, and diagnostics shows None.
    other = date(2026, 6, 2)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(other, store), other, None, None
    )
    assert store.get_row("2026-06-02")["boiler_kwh_by_kind"] is None
    block = _boiler_settlement_7d(SimpleNamespace(finance_day_store=store))
    assert block["days"][-1]["kwh_by_kind"] is None


async def test_seal_row_records_deviation_in_learning_journal(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    """The real seal call site writes one deviation line, once per sealed day."""
    from functools import partial

    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    day = date(2026, 6, 1)
    store = await _restart(hass)
    lines: list[dict[str, Any]] = []

    def append_line(category: str, item: str, **kw: Any) -> bool:
        lines.append({"category": category, "item": item, **kw})
        return True

    coord = _fake_coordinator(day, store)
    coord.learning_journal_store = SimpleNamespace(
        lines=lambda: list(lines), append_line=append_line
    )
    coord.decision_day_store = SimpleNamespace(
        get_row=lambda d: {"gap_counts": {"early_stop": 2}}
    )
    coord._journal_deviations = partial(AlphaEmsCoordinator._journal_deviations, coord)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    AlphaEmsCoordinator._seal_finance_row(coord, day, None, None)
    assert [(x["category"], x["item"]) for x in lines] == [
        ("deviation", "2026-06-01:early_stop:not_executed")
    ]
    assert lines[0]["new_value"]["class"] == "execution_error"
    assert lines[0]["status"] == "shadow"


def _month_from_rows(store: FinanceDayStore, month: str) -> dict[str, Any]:
    rows = [day_history.decode_row(store._days[d]) for d in store.days()]
    return day_history.build_month_records([r for r in rows if r])[month]


async def _late_wear_store(hass: HomeAssistant) -> tuple[FinanceDayStore, date]:
    """Month record built at seal time from a last-day row with null wear."""
    store = await _restart(hass)
    _month_rows(store, 2026, 6, 29)
    last = date(2026, 6, 30)
    AlphaEmsCoordinator._seal_finance_row(
        _fake_coordinator(last, store, with_sources=False), last, None, None
    )
    assert store.has_month_record("2026-06")
    return store, last


async def test_late_wear_completion_rebuilds_month_and_year(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store, last = await _late_wear_store(hass)
    stale = copy.deepcopy(store.period_records())
    calls: list[str] = []
    real = store.rebuild_periods
    store.rebuild_periods = lambda m: calls.append(m) or real(m)
    late = _fake_coordinator(last, store)
    assert AlphaEmsCoordinator._complete_finance_wear_fields(late) == 1
    assert calls == ["2026-06"]  # AC-5: one call, for the changed month only
    records = store.period_records()
    month = {k: v for k, v in records["months"]["2026-06"].items() if k != "status"}
    assert month == _month_from_rows(store, "2026-06")
    assert records["months"]["2026-06"] != stale["months"]["2026-06"]
    assert records["years"]["2026"] != stale["years"]["2026"]
    # AC-2: nothing left to complete, no rebuild
    calls.clear()
    assert AlphaEmsCoordinator._complete_finance_wear_fields(late) == 0
    assert calls == []


async def test_late_wear_rebuild_failure_is_a_warning(
    hass: HomeAssistant, monkeypatch: Any, caplog: pytest.LogCaptureFixture
) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    monkeypatch.setattr(mod, "settlement_assumptions", lambda _c: {})
    store, last = await _late_wear_store(hass)

    def boom(_m: Any) -> bool:
        raise RuntimeError("rebuild boom")

    store.rebuild_periods = boom
    late = _fake_coordinator(last, store)
    AlphaEmsCoordinator._complete_finance_wear_fields(late)
    assert "Finance wear completion failed: rebuild boom" in caplog.text


async def test_late_planned_cost_rebuilds_only_existing_month_record(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    for d in range(1, 31):
        iso = f"2026-06-{d:02d}"
        row = _row(iso, float(d))
        if d == 15:
            row["planned_net_cost_eur"] = None
        assert store.put_row(iso, row)
    store.rebuild_periods("2026-06")
    before = store.period_records()["months"]["2026-06"]["planned_net_cost_eur"]
    regret = {"steps": {"issued": {"value": 2.5, "label": "model"}}}
    coord = SimpleNamespace(
        finance_day_store=store,
        evidence_store=SimpleNamespace(get_day=lambda d: {"regret": regret}),
    )
    assert missed_mod.apply_planned_cost(coord, "2026-06-15", repair=True)
    after = store.period_records()["months"]["2026-06"]["planned_net_cost_eur"]
    assert after == pytest.approx(before + 2.5)
    month = store.period_records()["months"]["2026-06"]
    assert {k: v for k, v in month.items() if k != "status"} == _month_from_rows(
        store, "2026-06"
    )
    # open month without a record: the fill happens, no record is created
    other = await _restart(hass)
    _month_rows(other, 2026, 7, 3)
    other._days["2026-07-02"] = store._days["2026-06-15"]
    assert not other.has_month_record("2026-07")
    coord.finance_day_store = other
    missed_mod.apply_planned_cost(coord, "2026-07-02")
    assert not other.has_month_record("2026-07")


async def test_failing_period_refresh_does_not_hide_planned_cost_fill(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    store = await _restart(hass)
    row = _row("2026-06-15")
    row["planned_net_cost_eur"] = None
    assert store.put_row("2026-06-15", row)

    def boom(_m: str) -> bool:
        raise RuntimeError("no months")

    store.has_month_record = boom
    regret = {"steps": {"issued": {"value": 2.5, "label": "model"}}}
    coord = SimpleNamespace(
        finance_day_store=store,
        evidence_store=SimpleNamespace(get_day=lambda d: {"regret": regret}),
    )
    assert missed_mod.apply_planned_cost(coord, "2026-06-15") is True
    assert store.get_row("2026-06-15")["planned_net_cost_eur"] == 2.5
    assert "Period refresh of 2026-06-15 failed" in caplog.text
