"""EmsEvidenceStore: merge, restart, migration, read-only, retention, wiring."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import ems_evidence_store
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore

ENTRY = "entry1"
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _key(month: str) -> str:
    return f"alpha_ems_manager.{ENTRY}.ev.{month}"


def _store(hass: HomeAssistant, retention: int = 400) -> EmsEvidenceStore:
    return EmsEvidenceStore(hass, ENTRY, retention, now=lambda: NOW)


def _doc(month: str, days: dict[str, Any], version: int = 1) -> dict[str, Any]:
    return {
        "version": version,
        "minor_version": 1,
        "key": _key(month),
        "data": {"days": days},
    }


async def test_merge_replaces_only_the_named_section(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    assert store.merge_section("2026-06-10", "a", {"v": 1})
    assert store.merge_section("2026-06-10", "b", {"v": 2})
    assert store.merge_section("2026-06-11", "a", {"v": 9})
    assert store.merge_section("2026-06-10", "a", {"v": 3})
    assert store.get_day("2026-06-10") == {"a": {"v": 3}, "b": {"v": 2}}
    assert store.get_day("2026-06-11") == {"a": {"v": 9}}
    assert store.get_day("2026-06-12") is None


async def test_new_instance_returns_the_same_data(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    store.merge_section("2026-05-31", "a", {"v": 1})
    store.merge_section("2026-06-01", "a", {"v": 2})
    await store.async_flush()
    fresh = _store(hass)
    await fresh.async_load()
    assert fresh.days() == ["2026-05-31", "2026-06-01"]
    assert fresh.get_day("2026-05-31") == {"a": {"v": 1}}
    assert fresh.get_day("2026-06-01") == {"a": {"v": 2}}
    assert hass_storage[_key("2026-06")]["version"] == 1


async def test_invalid_sections_are_refused_and_counted(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    assert not store.merge_section("2026-06-10", "a", [1])  # type: ignore[arg-type]
    assert not store.merge_section("2026-06-10", "", {"v": 1})
    assert not store.merge_section("2026-06-10", "a", {"v": float("nan")})
    assert not store.merge_section("2026-06-10", "a", {"v": object()})
    assert store.refused == 4
    assert store.get_day("2026-06-10") is None
    assert store.counts()["sections"] == 0


async def test_unreadable_and_newer_partitions_are_read_only_and_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[_key("2026-04")] = _doc("2026-04", {"2026-04-01": "garbage"})
    hass_storage[_key("2026-05")] = _doc(
        "2026-05", {"2026-05-01": {"a": {"v": 1}}}, version=99
    )
    snap = {
        m: json.dumps(hass_storage[_key(m)], sort_keys=True)
        for m in ("2026-04", "2026-05")
    }
    store = _store(hass)
    await store.async_load()
    assert store.read_only_months() == ["2026-04", "2026-05"]
    assert store.get_day("2026-05-01") is None
    assert not store.merge_section("2026-05-20", "a", {"v": 1})
    assert store.merge_section("2026-06-01", "a", {"v": 2})  # other months work
    await store.async_flush()
    await store.async_prune()
    await store.async_remove()
    for m, text in snap.items():
        assert json.dumps(hass_storage[_key(m)], sort_keys=True) == text
    assert _key("2026-06") not in hass_storage  # writable one was removed
    assert store.counts()["read_only_partitions"] == 2


async def test_older_version_is_migrated_and_saved_current(
    hass: HomeAssistant, hass_storage: dict[str, Any], monkeypatch: Any
) -> None:
    seen: list[int] = []

    def migrate(old: int, data: dict[str, Any]) -> dict[str, Any]:
        seen.append(old)
        return {"days": {d: {"legacy": p} for d, p in data["days"].items()}}

    monkeypatch.setattr(ems_evidence_store, "migrate_evidence", migrate)
    monkeypatch.setattr(ems_evidence_store, "EVIDENCE_STORAGE_VERSION", 2)
    hass_storage[_key("2026-06")] = _doc("2026-06", {"2026-06-01": {"v": 1}}, version=1)
    store = _store(hass)
    await store.async_load()
    assert seen == [1]
    assert not store.read_only
    assert store.get_day("2026-06-01") == {"legacy": {"v": 1}}
    await store.async_flush()
    saved = hass_storage[_key("2026-06")]
    assert saved["version"] == 2
    assert saved["data"]["days"] == {"2026-06-01": {"legacy": {"v": 1}}}


async def test_retention_prunes_days_and_removes_emptied_partition(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[_key("2026-05")] = _doc("2026-05", {"2026-05-01": {"a": {"v": 1}}})
    hass_storage[_key("2026-06")] = _doc("2026-06", {"2026-06-01": {"a": {"v": 1}}})
    store = _store(hass, retention=30)  # cutoff 2026-05-16
    await store.async_load()
    await store.async_prune()
    assert store.days() == ["2026-06-01"]
    assert _key("2026-05") not in hass_storage
    assert _key("2026-06") in hass_storage


async def test_flush_writes_only_dirty_months(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[_key("2026-05")] = _doc("2026-05", {"2026-05-20": {"a": {"v": 1}}})
    store = _store(hass)
    await store.async_load()
    store.merge_section("2026-06-01", "a", {"v": 2})
    await store.async_flush()
    assert _key("2026-06") in hass_storage
    assert hass_storage[_key("2026-05")]["data"]["days"]["2026-05-20"] == {
        "a": {"v": 1}
    }


async def test_coordinator_wires_evidence_store_not_quarter_store(
    hass: HomeAssistant, setup_integration: Any
) -> None:
    coordinator = setup_integration.runtime_data
    assert isinstance(coordinator.evidence_store, EmsEvidenceStore)
    assert coordinator.evidence_store is not getattr(coordinator, "quarter_store", None)


async def test_regret_section_survives_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
    from custom_components.alpha_ems_manager.ems.insight.missed import StepActual
    from custom_components.alpha_ems_manager.ems.insight.regret_ladder import (
        SECTION_REGRET,
        ladder_from_flows,
        replay_issued,
        unavailable_record,
    )

    battery = BatterySpec(capacity_kwh=4.0, min_soc_frac=0.1, max_soc_frac=1.0)
    actuals = [
        StepActual(NOW + timedelta(minutes=15 * i), 0.3, 0.1, 0.30, 0.05)
        for i in range(4)
    ]
    flows = replay_issued([0.2, -0.2, 0.1, -0.1], actuals, battery, 2.0)
    idle = replay_issued([0.0] * 4, actuals, battery, 2.0)
    computed = ladder_from_flows(
        idle,
        actuals,
        2.0,
        0.02,
        0.0,
        UTC,
        issued_flows=idle,
        constrained_flows=flows,
        unconstrained_flows=flows,
    )
    partial = ladder_from_flows(
        idle,
        actuals,
        2.0,
        0.02,
        0.0,
        UTC,
        issued_flows=None,
        constrained_flows=flows,
        unconstrained_flows=flows,
        failures={"issued": "no_issued_plan"},
    )
    assert computed["split"] == "computed" and computed["quarters"]
    store = _store(hass)
    await store.async_load()
    assert store.merge_section("2026-06-10", SECTION_REGRET, computed)
    assert store.merge_section("2026-06-11", SECTION_REGRET, partial)
    assert store.merge_section("2026-06-12", SECTION_REGRET, unavailable_record("x"))
    assert store.refused == 0
    await store.async_flush()
    fresh = _store(hass)
    await fresh.async_load()
    assert fresh.section_count(SECTION_REGRET) == 3
    assert fresh.get_day("2026-06-10")[SECTION_REGRET] == json.loads(
        json.dumps(computed)
    )
    assert fresh.get_day("2026-06-11")[SECTION_REGRET]["split"] == "unavailable"
    assert fresh.get_day("2026-06-11")[SECTION_REGRET]["sum_eur"]["label"] == (
        "not computed"
    )
    assert fresh.get_day("2026-06-12")[SECTION_REGRET]["failed_step"] == "realised"


async def test_findings_section_survives_a_restart_and_version_load(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager.ems.insight.findings import (
        SECTION_FINDINGS,
        build_findings,
    )
    from custom_components.alpha_ems_manager.ems.insight.regret_ladder import (
        STEPS,
        LadderInput,
        build_regret_record,
    )

    zero = [0.0, 0.0]
    costs = dict.fromkeys(STEPS, zero) | {"realised": [0.7, 0.0]}
    findings = build_findings(
        build_regret_record(LadderInput(costs, ["00:00", "00:15"]))
    )
    store = _store(hass)
    await store.async_load()
    assert store.merge_section("2026-06-11", SECTION_FINDINGS, findings)
    assert store.merge_section("2026-06-10", SECTION_FINDINGS, findings)
    await store.async_flush()
    fresh = _store(hass)
    await fresh.async_load()
    assert fresh.section_count(SECTION_FINDINGS) == 2
    assert fresh.get_day("2026-06-11")[SECTION_FINDINGS] == json.loads(
        json.dumps(findings)
    )
    assert len(fresh.section_payloads(SECTION_FINDINGS)) == 2


async def test_findings_of_a_2027_day_survive_a_restart_with_a_2027_clock(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager.ems.insight.findings import (
        SECTION_FINDINGS,
    )

    now = datetime(2027, 2, 4, 12, 0, tzinfo=UTC)
    payload = {"day": {"listed": False}, "quarters": {}}
    store = EmsEvidenceStore(hass, ENTRY, 400, now=lambda: now)
    await store.async_load()
    assert store.merge_section("2027-02-03", SECTION_FINDINGS, payload)
    await store.async_flush()
    fresh = EmsEvidenceStore(hass, ENTRY, 400, now=lambda: now)
    await fresh.async_load()
    assert fresh.get_day("2027-02-03")[SECTION_FINDINGS] == payload


def _row(i: int) -> dict[str, Any]:
    return {"quarter_start": f"q{i:04d}", "price": 0.1}


def _fill(store: EmsEvidenceStore, day: str, start: int, count: int) -> None:
    quarters = {f"{n // 4:02d}:{n % 4 * 15:02d}": _row(start + n) for n in range(count)}
    assert store.merge_section(day, "quarter_history", {"quarters": quarters})


async def test_recent_quarter_history_bounds_orders_and_keeps_newest(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    await store.async_load()
    assert store.recent_quarter_history(96) == []
    _fill(store, "2026-06-14", 0, 60)
    _fill(store, "2026-06-15", 60, 60)
    rows = store.recent_quarter_history(96)
    assert [r["quarter_start"] for r in rows] == [f"q{i:04d}" for i in range(24, 120)]
    assert len(store.recent_quarter_history(5)) == 5
    assert store.recent_quarter_history(0) == []


async def test_recent_quarter_history_survives_flush_and_reload(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    _fill(store, "2026-06-14", 0, 10)
    _fill(store, "2026-06-15", 10, 10)
    before = store.recent_quarter_history(96)
    await store.async_flush()
    fresh = _store(hass)
    await fresh.async_load()
    assert fresh.recent_quarter_history(96) == before
    assert len(before) == 20


def _rec(i: int, size: int = 0) -> dict[str, Any]:
    return {"i": i, "pad": "x" * size}


async def test_plan_inputs_kept_28_days_pruned_29(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    store._months["2026-05"] = {
        "days": {
            "2026-05-18": {"plan_inputs": {"records": []}},  # today-28
            "2026-05-17": {"plan_inputs": {"records": []}},  # today-29
        }
    }
    store.merge_section("2026-06-15", "a", {"v": 1})  # triggers prune
    assert store.get_day("2026-05-18") == {"plan_inputs": {"records": []}}
    assert store.get_day("2026-05-17") is None
    assert "2026-05" in store._dirty


async def test_other_sections_keep_400_days_and_survive_plan_inputs_removal(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    await store.async_load()
    store._months["2026-05"] = {
        "days": {
            "2026-05-17": {"regret": {"v": 1}, "plan_inputs": {"records": [1]}},
            "2026-05-16": {"plan_inputs": {"records": [1]}},
        }
    }
    store.merge_section("2026-06-15", "a", {"v": 1})
    assert store.get_day("2026-05-17") == {"regret": {"v": 1}}
    assert store.get_day("2026-05-16") is None
    assert store.merge_section("2026-05-17", "regret", {"v": 2})


async def test_append_plan_input_caps_at_48_newest_in_order(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    await store.async_load()
    for i in range(49):
        assert store.append_plan_input("2026-06-15", _rec(i))
    records = store.get_day("2026-06-15")["plan_inputs"]["records"]
    assert [r["i"] for r in records] == list(range(1, 49))


async def test_append_plan_input_refused_for_old_day_and_read_only_month(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[_key("2026-06")] = _doc("2026-06", {}, version=99)
    store = _store(hass)
    await store.async_load()
    assert not store.append_plan_input("2026-06-10", _rec(1))
    assert store.get_day("2026-06-10") is None
    assert not store.append_plan_input("2026-05-17", _rec(1))
    assert store.append_plan_input("2026-05-18", _rec(1))
    assert store.get_day("2026-05-17") is None


async def test_plan_inputs_day_payload_is_bounded(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    for i in range(48):
        store.append_plan_input("2026-06-15", _rec(i, 3400))
    payload = store.get_day("2026-06-15")["plan_inputs"]
    assert len(json.dumps(payload)) <= 200 * 1024


async def test_old_format_quarter_row_loads_and_passes_the_ev_helper(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        SECTION_QUARTER_HISTORY,
        battery_discharged_during_ev,
        ev_discharge_quarters,
    )

    old = {
        "quarter_start": "2026-06-10T10:00:00+00:00",
        "measured_battery_kwh": -0.4,
        "measured_reason": None,
    }
    hass_storage[_key("2026-06")] = _doc(
        "2026-06",
        {"2026-06-10": {SECTION_QUARTER_HISTORY: {"quarters": {"10:00": old}}}},
    )
    store = _store(hass)
    await store.async_load()
    rows = store.recent_quarter_history(96)
    assert rows and rows[0]["quarter_start"] == old["quarter_start"]
    assert battery_discharged_during_ev(rows[0]) is False
    assert ev_discharge_quarters(rows) == []


def _full_record(i: int, steps: int = 192, v: int = 2) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.ems.insight.plan_inputs import COLUMNS

    width = len(COLUMNS) if v == 2 else 7
    rec: dict[str, Any] = {
        "v": v,
        "t": f"2026-06-15T{i // 60:02d}:{i % 60:02d}:00+00:00",
        "i": i,
        "steps": steps,
        "export_margin_eur_kwh": [0.1234] * steps,
        "rows": [[-0.12345, 0.23456, 0.34567, 0.45678, 0.5, 0.6, 0.7, 0.123, 1, 12.5]]
        * steps,
    }
    if v == 2:
        rec["columns"] = list(COLUMNS)
    else:
        rec["rows"] = [r[:width] for r in rec["rows"]]
    return rec


def test_budget_has_headroom_for_48_full_size_records() -> None:
    size = len(json.dumps(_full_record(0), separators=(",", ":")))
    assert 48 * size <= ems_evidence_store.PLAN_INPUTS_MAX_BYTES_PER_DAY


async def test_append_plan_input_drops_oldest_to_fit_budget_keeps_newest(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    monkeypatch.setattr(ems_evidence_store, "PLAN_INPUTS_MAX_BYTES_PER_DAY", 1000)
    store = _store(hass)
    await store.async_load()
    for i in range(6):
        assert store.append_plan_input("2026-06-15", _rec(i, 300))
    records = store.get_day("2026-06-15")["plan_inputs"]["records"]
    assert [r["i"] for r in records] == [3, 4, 5]
    assert sum(len(json.dumps(r, separators=(",", ":"))) for r in records) <= 1000


async def test_over_budget_record_refused_counted_others_untouched(
    hass: HomeAssistant, monkeypatch: Any
) -> None:
    monkeypatch.setattr(ems_evidence_store, "PLAN_INPUTS_MAX_BYTES_PER_DAY", 1000)
    store = _store(hass)
    await store.async_load()
    assert store.append_plan_input("2026-06-15", _rec(1, 100))
    assert store.append_plan_input("2026-06-15", _rec(2, 100))
    assert not store.append_plan_input("2026-06-15", _rec(3, 2000))
    assert store.plan_inputs_refused == 1
    records = store.get_day("2026-06-15")["plan_inputs"]["records"]
    assert [r["i"] for r in records] == [1, 2]


async def test_v1_and_v2_records_survive_restart_without_migration(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    assert ems_evidence_store.EVIDENCE_STORAGE_VERSION == 1
    v1 = _full_record(1, steps=4, v=1)
    hass_storage[_key("2026-06")] = _doc(
        "2026-06", {"2026-06-15": {"plan_inputs": {"records": [v1]}}}
    )
    store = _store(hass)
    await store.async_load()
    assert store.get_day("2026-06-15")["plan_inputs"]["records"] == [v1]
    v2 = _full_record(2, steps=4, v=2)
    assert store.append_plan_input("2026-06-15", v2)
    await store.async_flush()
    again = _store(hass)
    await again.async_load()
    records = again.get_day("2026-06-15")["plan_inputs"]["records"]
    assert records == [v1, v2]


def _alloc(day: str) -> dict[str, Any]:
    return {"quarters": {"10:00": {"schema": "battery_flow_allocation_v1", "d": day}}}


async def test_battery_allocation_kept_400_days_pruned_beyond(  # AC-6
    hass: HomeAssistant,
) -> None:
    store = _store(hass)  # NOW 2026-06-15: cutoff 2025-05-11
    await store.async_load()
    store._months["2025-05"] = {
        "days": {
            "2025-05-11": {"battery_allocation": _alloc("kept")},
            "2025-05-10": {"battery_allocation": _alloc("gone")},
        }
    }
    await store.async_prune()
    assert store.get_day("2025-05-11") == {"battery_allocation": _alloc("kept")}
    assert store.get_day("2025-05-10") is None
    assert store.merge_section("2025-05-11", "battery_allocation", _alloc("new"))
    assert not store.merge_section("2025-05-10", "battery_allocation", _alloc("x"))


async def test_file_without_battery_allocation_loads_unchanged(  # AC-7
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    days = {
        "2026-06-10": {
            "plans": {"quarters": {"10:00": {"p": 1}}},
            "execution": {"quarters": {"10:00": {"e": 1}}},
            "quarter_history": {"quarters": {"10:00": {"h": 1}}},
            "regret": {"v": 1},
        }
    }
    hass_storage[_key("2026-06")] = _doc("2026-06", days)
    store = _store(hass)
    await store.async_load()
    assert store.get_day("2026-06-10") == days["2026-06-10"]
    assert "battery_allocation" not in store.get_day("2026-06-10")
    assert store.get_day("2026-06-10").get("battery_allocation") is None


async def test_battery_allocation_round_trip_keeps_every_section(  # AC-7, AC-8
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    sections = {
        "plans": {"quarters": {"10:00": {"p": 1}}},
        "execution": {"quarters": {"10:00": {"e": 1}}},
        "quarter_history": {"quarters": {"10:00": {"h": 1}}},
        "regret": {"v": 1},
        "battery_allocation": _alloc("rt"),
    }
    for name, payload in sections.items():
        assert store.merge_section("2026-06-10", name, payload)
    await store.async_flush()
    fresh = _store(hass)
    await fresh.async_load()
    assert fresh.get_day("2026-06-10") == sections
    assert hass_storage[_key("2026-06")]["version"] == 1
    assert ems_evidence_store.EVIDENCE_STORAGE_VERSION == 1
