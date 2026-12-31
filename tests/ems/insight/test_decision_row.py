"""Tests for the compact decision row."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import DECISION_DAY_MAX_ROW_BYTES
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight import decision_row as dr
from custom_components.alpha_ems_manager.ems.insight.regret_attribution import (
    CATEGORIES,
    unavailable_attribution,
)


def _c(value):
    return {"value": value, "label": "measured"}


NC = {"label": "not computed", "reason": "no_samples"}


def _q(planned, measured, gap=None):
    return {
        "planned_battery_kwh": _c(planned) if planned is not None else NC,
        "measured_battery_kwh": _c(measured) if measured is not None else NC,
        "execution_gap": gap,
    }


def _sections():
    cats = {c: {"value": 0.1 * (i + 1), "basis": "x"} for i, c in enumerate(CATEGORIES)}
    cats["non_executable"] = NC
    return {
        "execution": {
            "quarters": {
                "00:00": _q(1.0, 0.8),
                "00:15": _q(2.0, 0.1, "not_executed"),
                "00:30": _q(-1.5, -1.0),
                "00:45": _q(-0.5, None),
                "01:00": _q(None, 0.4),
            }
        },
        "quarter_history": {
            "quarters": {
                "00:00": {"soc_end_pct": 40.0},
                "00:15": {"soc_end_pct": 12.5},
                "00:30": {"soc_end_pct": None},
            }
        },
        "attribution": {"split": "computed", "reason": None, "categories": cats},
        "findings": {
            "day": {"regret_eur": 1.0, "label": "m", "reason": "dominant_forecast"},
            "quarters": {
                "00:00": {
                    "regret_eur": 0.2,
                    "label": "m",
                    "reason": "dominant_forecast",
                },
                "00:15": {
                    "regret_eur": 0.3,
                    "label": "m",
                    "reason": "dominant_execution",
                },
                "00:30": NC,
            },
        },
    }


FINANCE = {
    "missed_eur": 0.7,
    "cycles": 0.4,
    "wear_eur": 0.12,
    "net_result_eur": 1.5,
    "tariff": "dynamic",
}
EXTERNAL = {
    "minutes_below_reserve": 15,
    "load_forecast_bias_pct": -3.2,
    "load_forecast_wape_pct": 21.0,
    "pv_forecast_bias_pct": 4.1,
    "pv_forecast_wape_pct": 30.5,
    "regime": "post_netting",
}


def _full():
    return dr.build_decision_row("2026-03-02", _sections(), FINANCE, EXTERNAL)


def test_field_set_and_schema() -> None:
    row = _full()
    assert tuple(row) == dr.FIELDS
    assert row["schema"] == dr.SCHEMA == 7
    assert row["date"] == "2026-03-02"
    assert row["missed_eur"] == 0.7 and row["tariff"] == "dynamic"
    assert row["regime"] == "post_netting" and row["minutes_below_reserve"] == 15
    assert row["lowest_soc_pct"] == 12.5
    assert row["signals"] == {"dominant_execution": 1, "dominant_forecast": 2}


def test_kwh_sums_and_unmeasured_quarter_excluded() -> None:
    row = _full()
    assert row["planned_charge_kwh"] == 3.0
    assert row["planned_discharge_kwh"] == 2.0
    assert row["executed_charge_kwh"] == 1.3  # 0.8 + 0.1 + 0.4
    assert row["executed_discharge_kwh"] == 1.0  # the unmeasured quarter is not 0
    assert row["deviation_quarters"] == 1
    assert row["reasons"]["unmeasured_quarters"] == "1"


def test_regret_categories_equal_attribution_totals() -> None:
    sections = _sections()
    row = dr.build_decision_row("2026-03-02", sections, FINANCE, EXTERNAL)
    cats = sections["attribution"]["categories"]
    for name in CATEGORIES:
        expected = cats[name].get("value")
        assert row["regret_categories"][name] == expected
    assert row["regret_categories"]["non_executable"] is None


def test_unavailable_attribution_is_none_with_reason() -> None:
    sections = _sections()
    sections["attribution"] = unavailable_attribution("no_ladder")
    row = dr.build_decision_row("d", sections, FINANCE, EXTERNAL)
    assert row["regret_categories"] is None
    assert row["reasons"]["regret_categories"] == "no_ladder"
    del sections["attribution"]
    row = dr.build_decision_row("d", sections, FINANCE, EXTERNAL)
    assert row["regret_categories"] is None
    assert row["reasons"]["regret_categories"] == "no_source"


def test_day_without_findings() -> None:
    sections = _sections()
    del sections["findings"]
    row = dr.build_decision_row("d", sections, FINANCE, EXTERNAL)
    assert row["signals"] is None
    assert row["reasons"]["signals"] == "no_source"


def test_empty_sources_give_none_with_reason_never_zero() -> None:
    row = dr.build_decision_row("d", None, None, None)
    for name in dr.FIELDS:
        if name in (
            "date",
            "schema",
            "reasons",
            "holds",
            "gap_counts",
            "error_register",
            "planned_charge_raw_kwh",
            "planned_discharge_raw_kwh",
            "planned_basis",
            "planned_over_feasible",
        ):
            continue
        assert row[name] is None, name
        expected = (
            "counter_missing" if name == "battery_charged_total_kwh" else "no_source"
        )
        assert row["reasons"][name] == expected, name


def test_gaps_only_quarters_no_measurement() -> None:
    sections = {"execution": {"quarters": {"00:00": _q(1.0, None)}}}
    row = dr.build_decision_row("d", sections)
    assert row["executed_charge_kwh"] is None
    assert row["reasons"]["executed_charge_kwh"] == "no_measurement"
    assert row["planned_charge_kwh"] == 1.0


def test_unnecessary_eur_has_no_source() -> None:
    row = _full()
    assert row["unnecessary_eur"] is None
    assert row["reasons"]["unnecessary_eur"] == "no_source"


def test_size_and_reason_length() -> None:
    row = _full()
    assert len(json.dumps(row)) < DECISION_DAY_MAX_ROW_BYTES
    empty = dr.build_decision_row("d", None)
    assert len(json.dumps(empty)) < DECISION_DAY_MAX_ROW_BYTES
    long = dr.encode_row({"reasons": {"x" * 80: "y" * 80}})
    ((k, v),) = long["reasons"].items()
    assert len(k) == len(v) == dr.MAX_REASON_CHARS


def test_round_trip_and_unknown_field_dropped() -> None:
    row = _full()
    assert dr.decode_row(json.loads(json.dumps(row))) == row
    assert dr.decode_row({**row, "extra": 1}) == row
    assert dr.decode_row("nope") is None
    assert tuple(dr.decode_row({})) == dr.FIELDS


def test_hold_leak_quarter_counts_as_deviation() -> None:
    sections = _sections()
    base = dr.build_decision_row("2026-03-02", sections, FINANCE, EXTERNAL)
    sections["execution"]["quarters"]["01:15"] = _q(0.0, -0.2, "hold_leak")
    row = dr.build_decision_row("2026-03-02", sections, FINANCE, EXTERNAL)
    assert row["deviation_quarters"] == base["deviation_quarters"] + 1 == 2


# --- hold list (#3784) -----------------------------------------------------


def _hold(n: int) -> dict:
    from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
        HoldDecision,
        HoldSettlement,
        encode_settlement,
    )

    decision = HoldDecision(f"q{n}", f"q{n + 1}", 50.0, 50.0, 1.0)
    return encode_settlement(HoldSettlement(decision, 1.0, 0.5, 0.5))


def test_the_hold_cap_is_24_and_the_25th_drops_the_oldest() -> None:
    assert dr.MAX_HOLDS_PER_DAY == 24
    holds: list = []
    for n in range(25):
        holds = dr.append_hold(holds, _hold(n))
    assert len(holds) == 24
    assert [h["start_quarter"] for h in holds] == [f"q{n}" for n in range(1, 25)]


def test_encode_row_caps_and_drops_invalid_holds() -> None:
    raw = {"holds": [_hold(n) for n in range(30)] + ["junk", {"schema": 99}]}
    row = dr.encode_row(raw)
    assert len(row["holds"]) == 24
    assert row["holds"][0]["start_quarter"] == "q6"
    assert dr.encode_row({"holds": ["junk"]})["holds"] is None
    assert dr.encode_row({})["holds"] is None


def _hold_v1(n: int) -> dict:
    hold = _hold(n)
    for key in ("basis", "leak_kwh", "leak_eur_indicative", "leak_reason"):
        del hold[key]
    hold["schema"] = 1
    return hold


def test_replace_hold_replaces_in_place_without_duplicating() -> None:
    holds = [_hold(n) for n in range(3)]
    new = {**_hold(1), "leak_kwh": 0.4, "leak_eur_indicative": 0.05}
    got = dr.replace_hold(holds, new)
    assert [h["start_quarter"] for h in got] == ["q0", "q1", "q2"]
    assert got[1]["leak_kwh"] == 0.4 and got[0]["leak_kwh"] is None
    assert dr.append_hold(holds, new)[-1]["start_quarter"] == "q1"  # unchanged
    assert len(dr.append_hold(holds, new)) == 4


def test_replace_hold_appends_without_a_match_and_keeps_the_cap() -> None:
    assert [h["start_quarter"] for h in dr.replace_hold(None, _hold(5))] == ["q5"]
    holds = [_hold(n) for n in range(24)]
    got = dr.replace_hold(holds, _hold(99))
    assert len(got) == 24
    assert got[0]["start_quarter"] == "q1" and got[-1]["start_quarter"] == "q99"
    assert dr.replace_hold(holds, "junk") == holds


def test_replace_hold_keeps_a_stored_schema_1_neighbour_as_the_current_schema() -> None:
    holds = [_hold_v1(0), _hold(1)]
    got = dr.replace_hold(holds, {**_hold(1), "leak_kwh": 0.2})
    assert [h["start_quarter"] for h in got] == ["q0", "q1"]
    assert got[0]["schema"] == 4 and got[0]["leak_kwh"] is None
    assert got[0]["settled_kwh"] is None  # unknown for a legacy row, not invented
    assert got[0]["settlement_eur"] == 0.5 and got[1]["leak_kwh"] == 0.2


def test_utilisation_fields_from_the_finance_row_and_schema_1_decodes_none() -> None:
    finance = dict(FINANCE)
    finance.update(
        plain_self_consumption_cost_eur=3.0,
        actual_net_cost_eur=2.0,
        hindsight_cost_eur=1.0,
    )
    row = dr.build_decision_row("2026-03-02", _sections(), finance, EXTERNAL)
    assert row["utilisation_numerator_eur"] == 1.0
    assert row["utilisation_denominator_eur"] == 2.0
    assert row["utilisation_ratio"] == 0.5
    assert "regime" in dr.FIELDS and dr.FIELDS.count("regime") == 1
    bare = dr.build_decision_row("2026-03-02", _sections(), FINANCE, EXTERNAL)
    assert bare["utilisation_ratio"] is None
    assert bare["reasons"]["utilisation_ratio"] == "no_source"
    old = {k: v for k, v in row.items() if not k.startswith("utilisation_")}
    old["schema"] = 1
    got = dr.decode_row(old)
    assert got is not None
    assert got["utilisation_ratio"] is None
    assert got["utilisation_numerator_eur"] is None


def test_charged_total_is_the_counter_delta_next_to_the_traced_quarters() -> None:
    external = {
        **EXTERNAL,
        "battery_charged_total_kwh": 2.4,
        "battery_charged_total_reason": None,
    }
    row = dr.build_decision_row("2026-03-02", _sections(), FINANCE, external)
    assert row["battery_charged_total_kwh"] == 2.4
    assert row["executed_charge_kwh"] == 1.3  # traced quarters only
    assert row["reasons"]["unmeasured_quarters"] == "1"
    assert "battery_charged_total_kwh" not in row["reasons"]


def test_charged_total_missing_is_null_with_a_reason_never_zero() -> None:
    row = _full()
    assert row["battery_charged_total_kwh"] is None
    assert row["reasons"]["battery_charged_total_kwh"] == "counter_missing"
    external = {
        "battery_charged_total_kwh": None,
        "battery_charged_total_reason": "counter_reset",
    }
    row = dr.build_decision_row("2026-03-02", _sections(), FINANCE, external)
    assert row["battery_charged_total_kwh"] is None
    assert row["reasons"]["battery_charged_total_kwh"] == "counter_reset"


def test_schema_3_row_decodes_with_the_charged_total_null() -> None:
    old = {k: v for k, v in _full().items() if k != "battery_charged_total_kwh"}
    old["schema"] = 3
    got = dr.decode_row(old)
    assert got["schema"] == 7 and got["battery_charged_total_kwh"] is None


def test_gap_counts_and_error_register_a_to_f() -> None:
    gaps = {"early_stop": {"r": 3}, "booking_skip": {"x": 2, "y": 1}}
    row = dr.build_decision_row(
        "2026-03-02", _sections(), FINANCE, {**EXTERNAL, "gap_counts": gaps}
    )
    assert row["gap_counts"] == gaps
    reg = row["error_register"]
    assert tuple(reg) == dr.ERROR_CATEGORIES
    assert reg["a"] == {"count": 3, "eur": None, "source": "gap_counts"}
    assert reg["b"] == {"count": 3, "eur": None, "source": "gap_counts"}
    assert reg["d"]["source"] == "no_source" and reg["f"]["source"] == "no_source"
    for entry in reg.values():
        assert set(entry) == {"count", "eur", "source"}


def test_error_register_without_sources_is_no_source_never_zero() -> None:
    row = _full()
    assert row["gap_counts"] is None
    reg = row["error_register"]
    assert reg["a"] == {"count": None, "eur": None, "source": "no_source"}
    assert reg["b"]["source"] == "no_source"


def test_error_register_regret_categories_c_and_e() -> None:
    row = {
        "regret_categories": {
            "non_executable": 0.5,
            "model": 0.25,
            "forecast_load": 1.0,
            "forecast_pv": None,
        },
        "signals": {"dominant_model": 2, "dominant_forecast_load": 1},
    }
    dr._error_register(row)
    assert row["error_register"]["c"] == {
        "count": 2,
        "eur": 0.75,
        "source": "regret_attribution",
    }
    assert row["error_register"]["e"]["eur"] == 1.0
    assert row["error_register"]["e"]["count"] == 1


def test_schema_4_row_decodes_with_the_new_fields_none_and_reasons_untouched() -> None:
    old = {
        k: v for k, v in _full().items() if k not in ("gap_counts", "error_register")
    }
    old["schema"] = 4
    got = dr.decode_row(old)
    assert got["schema"] == 7
    assert got["gap_counts"] is None and got["error_register"] is None
    assert got["reasons"] == old["reasons"]


def test_schema_5_row_decodes_with_the_planned_fields_none_and_old_values_kept() -> (
    None
):
    old = {
        k: v
        for k, v in _full().items()
        if k
        not in (
            "planned_charge_raw_kwh",
            "planned_discharge_raw_kwh",
            "planned_basis",
            "planned_over_feasible",
        )
    }
    old["schema"] = 5
    got = dr.decode_row(old)
    assert got["schema"] == 7
    for name in (
        "planned_charge_raw_kwh",
        "planned_discharge_raw_kwh",
        "planned_basis",
        "planned_over_feasible",
    ):
        assert got[name] is None
    assert got["planned_charge_kwh"] == old["planned_charge_kwh"]
    assert got["planned_discharge_kwh"] == old["planned_discharge_kwh"]


# --- planned totals through the window-energy helper (schema 6) ---

_T0 = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)


def _spec() -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.10,
        max_soc_frac=0.95,
        bands=(EfficiencyBand(5.0, 0.9, 0.9),),
    )


def _day(plans, socs=None):
    """Execution section from ``plans`` (kWh) with the start SoC per quarter."""
    quarters = {}
    for i, planned in enumerate(plans):
        slot = _T0 + timedelta(minutes=15 * i)
        entry = _q(planned, None)
        entry["quarter_start"] = slot.isoformat()
        if socs is not None and socs[i] is not None:
            entry["soc_start_pct"] = socs[i]
        quarters[slot.strftime("%H:%M")] = entry
    return {"execution": {"quarters": quarters}}


INFEASIBLE = ([-2.0] * 4, [30.0, None, None, None])
CYCLE = ([-3.0, 3.0, 3.0, -3.0], [50.0, 16.7, 43.7, 70.7])


def test_infeasible_day_is_capped_and_raw_is_kept() -> None:
    row = dr.build_decision_row(
        "2026-03-02", _day(*INFEASIBLE), None, {"battery_spec": _spec()}
    )
    assert row["planned_discharge_kwh"] == 1.8
    assert row["planned_discharge_raw_kwh"] == 8.0
    assert row["planned_over_feasible"] is True
    assert row["planned_basis"] == "rolling_first_row"
    assert "planned_discharge_kwh" not in row["reasons"]


def test_multi_cycle_feasible_day_is_not_capped() -> None:
    row = dr.build_decision_row(
        "2026-03-02", _day(*CYCLE), None, {"battery_spec": _spec()}
    )
    assert row["planned_charge_kwh"] == row["planned_charge_raw_kwh"] == 6.0
    assert row["planned_discharge_kwh"] == row["planned_discharge_raw_kwh"] == 6.0
    assert row["planned_over_feasible"] is False


def test_without_soc_or_spec_the_raw_sum_is_kept_and_flagged() -> None:
    no_soc = dr.build_decision_row(
        "2026-03-02", _day(INFEASIBLE[0]), None, {"battery_spec": _spec()}
    )
    no_spec = dr.build_decision_row("2026-03-02", _day(*INFEASIBLE), None, {})
    for row in (no_soc, no_spec):
        assert row["planned_discharge_kwh"] == row["planned_discharge_raw_kwh"] == 8.0
        assert row["planned_over_feasible"] is None
        assert row["reasons"]["planned_discharge_kwh"] == dr.REASON_CAP_UNKNOWN


def _cycle_sections(prices):
    quarters = {
        f"q{i}": {
            "quarter_start": f"2026-03-02T{i // 4:02d}:{i % 4 * 15:02d}:00+00:00",
            "price": p,
        }
        for i, p in enumerate(prices)
    }
    return {**_sections(), dr.SECTION_QUARTER_HISTORY: {"quarters": quarters}}


_CYCLE = {
    "start": "2026-03-02T00:00:00+00:00",
    "end": "2026-03-02T03:00:00+00:00",
    "charged_kwh": 2.0,
    "discharged_kwh": 2.0,
}


def test_unnecessary_cycle_fields_and_error_register_d() -> None:
    ext = {**EXTERNAL, "cycle_details": [_CYCLE], "cycle_wear_eur_per_dc_kwh": 0.02}
    row = dr.build_decision_row("2026-03-02", _cycle_sections([0.10] * 8), FINANCE, ext)
    assert row["unnecessary_cycle_count"] == 1
    assert row["unnecessary_cycle_kwh"] == 2.0
    assert row["unnecessary_cycle_eur"] == pytest.approx(0.04)
    assert row["reasons"]["unnecessary_cycle"] == "no_profitable_discharge"
    assert row["error_register"]["d"] == {
        "count": 1,
        "eur": row["unnecessary_cycle_eur"],
        "source": "cycle_settlements",
    }
    assert row["unnecessary_eur"] is None  # the old field stays no_source
    assert row["reasons"]["unnecessary_eur"] == "no_source"


def test_unnecessary_cycle_profitable_day_registers_zero_count() -> None:
    ext = {**EXTERNAL, "cycle_details": [_CYCLE], "cycle_wear_eur_per_dc_kwh": 0.02}
    row = dr.build_decision_row(
        "2026-03-02", _cycle_sections([0.10] * 4 + [0.40] * 4), FINANCE, ext
    )
    assert row["unnecessary_cycle_count"] == 0
    assert row["error_register"]["d"]["count"] == 0


def test_day_without_cycle_data_keeps_no_source() -> None:
    for ext in (EXTERNAL, {**EXTERNAL, "cycle_details": []}):
        row = dr.build_decision_row(
            "2026-03-02", _cycle_sections([0.1] * 8), FINANCE, ext
        )
        assert row["unnecessary_cycle_kwh"] is None
        assert row["reasons"]["unnecessary_cycle_kwh"] == "no_source"
        assert row["error_register"]["d"]["source"] == "no_source"


# --- load_error_drivers (#5127) ---------------------------------------------


def test_load_error_drivers_missing_decodes_to_none() -> None:
    """AC-5: a stored row from before the field decodes with None."""
    row = _full()
    row.pop("load_error_drivers", None)
    assert dr.decode_row(row)["load_error_drivers"] is None
    assert "load_error_drivers" in dr.FIELDS


def test_load_error_drivers_unknown_parts_are_none_with_reason() -> None:
    """AC-1: unknown parts are None (never 0) with a reason."""
    ext = {
        **EXTERNAL,
        "load_error_drivers": {
            "error_kwh": 2.0,
            "actual_kwh": 10.0,
            "weekday": 2,
            "holiday": False,
            "airco_kwh": 1.5,
        },
    }
    row = dr.build_decision_row("2026-03-02", _sections(), FINANCE, ext)
    drv = row["load_error_drivers"]
    assert drv["airco_kwh"] == 1.5 and drv["error_kwh"] == 2.0
    assert drv["ev_kwh"] is None and drv["absent"] is None
    assert drv["reasons"]["ev_kwh"] == drv["reasons"]["absent"] == "no_source"
    assert "airco_kwh" not in drv["reasons"]
    assert dr.decode_row(json.loads(json.dumps(row)))["load_error_drivers"] == drv
    none = dr.build_decision_row("2026-03-02", _sections(), FINANCE, EXTERNAL)
    assert none["load_error_drivers"] is None


# --- pv_error_day_parts / pv_error_eur (#5129) -------------------------------

_PV_PARTS = {
    "morning": {"bias_pct": 5.0, "wape_pct": 12.5, "actual_kwh": 1.2, "n": 8},
    "midday": {"bias_pct": -3.0, "wape_pct": 9.0, "actual_kwh": 4.0, "n": 16},
}
_PV_EUR = {"sum_eur": 0.31, "days_with_value": 1, "days_without_value": 0}


def test_pv_error_fields_round_trip_with_bounded_keys() -> None:
    """AC-1: day parts and EUR weight are stored, junk keys are dropped."""
    ext = {
        **EXTERNAL,
        "pv_error_day_parts": {**_PV_PARTS, "night": {"n": 1}},
        "pv_error_eur": {**_PV_EUR, "junk": 1},
    }
    row = dr.build_decision_row("2026-03-02", _sections(), FINANCE, ext)
    assert set(row["pv_error_day_parts"]) == {"morning", "midday"}
    assert row["pv_error_day_parts"]["morning"] == _PV_PARTS["morning"]
    assert row["pv_error_eur"] == _PV_EUR
    assert "pv_error_day_parts" not in row["reasons"]
    assert dr.decode_row(json.loads(json.dumps(row)))["pv_error_eur"] == _PV_EUR


def test_pv_error_fields_without_source_are_none_with_reason() -> None:
    """AC-2: no snapshot gives None with no_source."""
    row = dr.build_decision_row("2026-03-02", _sections(), FINANCE, EXTERNAL)
    for name in ("pv_error_day_parts", "pv_error_eur"):
        assert row[name] is None
        assert row["reasons"][name] == "no_source"


def test_pv_error_fields_missing_in_old_row_decode_to_none() -> None:
    """AC-3: a row from before the change decodes with None."""
    row = _full()
    row.pop("pv_error_day_parts", None)
    row.pop("pv_error_eur", None)
    out = dr.decode_row(row)
    assert out["pv_error_day_parts"] is None and out["pv_error_eur"] is None
