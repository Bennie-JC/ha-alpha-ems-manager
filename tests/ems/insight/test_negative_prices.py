"""Negative-price quarters and the EMS actions in them (synthetic fixtures)."""

import json

import pytest

from custom_components.alpha_ems_manager.const import DECISION_DAY_MAX_BYTES
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight import decision_row as dr
from custom_components.alpha_ems_manager.ems.insight import negative_prices as np_


def _q(**kw):
    base = {
        "price": 0.1,
        "export_price_eur_kwh": 0.05,
        "grid_net_kwh": 0.0,
        "price_estimated": False,
        "planned_action": "self_consume",
        "battery_held": None,
        "measured_battery_kwh": 0.0,
        "planned_battery_kwh": 0.0,
        "steering": "lp",
    }
    return {**base, **kw}


def _run(quarters, execution=None, spec=None):
    return np_.day_negative_prices(
        {f"q{i}": q for i, q in enumerate(quarters)}, execution or {}, spec
    )


def test_counts_and_zero_price_counts_in_neither() -> None:
    out = _run(
        [
            _q(price=-0.1),
            _q(price=0.0, export_price_eur_kwh=0.0),
            _q(export_price_eur_kwh=-0.02),
            _q(),
        ]
    )
    assert out["negative_import_quarters"] == 1
    assert out["negative_export_quarters"] == 1


def test_charged_from_grid_min_and_threshold() -> None:
    out = _run(
        [
            _q(
                price=-0.2,
                planned_action="charge",
                measured_battery_kwh=1.0,
                grid_net_kwh=1.5,
            ),
            _q(
                price=-0.2,
                planned_action="charge",
                measured_battery_kwh=0.05,
                grid_net_kwh=1.5,
            ),
        ]
    )
    cls = out["classes"]["charged_from_grid"]
    assert cls["quarters"] == 1
    assert cls["kwh"] == 1.0 and cls["eur"] == pytest.approx(0.2)


def test_charged_kwh_is_limited_by_grid() -> None:
    out = _run(
        [
            _q(
                price=-0.1,
                planned_action="charge",
                measured_battery_kwh=2.0,
                grid_net_kwh=0.5,
            )
        ]
    )
    assert out["classes"]["charged_from_grid"]["kwh"] == 0.5


@pytest.mark.parametrize("held", [False, None])
def test_held_needs_battery_held_true(held) -> None:
    out = _run(
        [
            _q(price=-0.1, planned_action="hold", battery_held=True, grid_net_kwh=0.4),
            _q(price=-0.1, planned_action="hold", battery_held=held, grid_net_kwh=0.4),
        ]
    )
    cls = out["classes"]["held"]
    assert cls["quarters"] == 1 and cls["kwh"] == 0.4
    assert cls["eur"] is None and cls["reason"] == "not_priced"


def test_exported_at_negative_price_and_curtailment() -> None:
    out = _run([_q(export_price_eur_kwh=-0.05, grid_net_kwh=-2.0)])
    exp = out["classes"]["exported_at_negative_price"]
    assert exp["kwh"] == 2.0 and exp["eur"] == pytest.approx(-0.1)
    cur = out["classes"]["curtailment_not_possible"]
    assert cur["quarters"] == 1 and cur["eur"] is None
    assert cur["reason"] == "curtail_no_executable_path"
    other = _run(
        [_q(export_price_eur_kwh=-0.05, grid_net_kwh=-2.0, steering="own_mode")]
    )
    assert other["classes"]["curtailment_not_possible"]["quarters"] == 0
    assert other["classes"]["exported_at_negative_price"]["quarters"] == 1


def test_estimated_only_not_executed_and_unknown_estimation() -> None:
    charge = {
        "planned_action": "charge",
        "price": -0.1,
        "planned_battery_kwh": 2.0,
        "soc_start_pct": 50.0,
    }
    quarters = [
        _q(**charge, price_estimated=True),
        _q(**charge, price_estimated=None),
        _q(**charge, price_estimated=False),
        _q(**charge, price_estimated=True),
    ]
    execution = {
        "q0": {"execution_gap": "not_executed"},
        "q1": {"execution_gap": "not_executed"},
        "q2": {"execution_gap": "not_executed"},
        "q3": {"execution_gap": None},
    }
    out = _run(quarters, execution, _SPEC)
    cls = out["classes"]["estimated_only_not_executed"]
    assert cls["quarters"] == 1 and cls["eur"] == pytest.approx(0.2)
    assert out["unknown_estimation_quarters"] == 1


def test_skipped_and_empty_classes_are_none_never_zero() -> None:
    out = _run([_q(price=None), _q(grid_net_kwh=None), _q(price=-0.1)])
    assert out["skipped_quarters"] == {"no_price": 1, "no_grid": 1}
    assert out["negative_import_quarters"] == 1
    for cls in out["classes"].values():
        assert cls["eur"] is None and cls["reason"]
    none = _run([_q(price=None)])
    assert none["negative_import_quarters"] is None and none["reason"]
    assert np_.day_negative_prices(None)["negative_import_quarters"] is None


def _sections(quarters, execution=None):
    return {
        "quarter_history": {"quarters": quarters},
        "execution": {"quarters": execution or {}},
    }


def test_decision_row_carries_the_fields_and_stays_small() -> None:
    quarters = {
        f"q{i}": _q(
            price=-0.1,
            export_price_eur_kwh=-0.1,
            grid_net_kwh=1.0,
            planned_action="charge",
            measured_battery_kwh=1.0,
        )
        for i in range(96)
    }
    row = dr.build_decision_row("2026-03-02", _sections(quarters))
    assert row["schema"] == dr.SCHEMA == 7
    assert row["negative_import_quarters"] == 96
    assert row["negative_price_actions"]["charged_from_grid"]["quarters"] == 96
    assert row["reasons"]["negative_price_held"] == "no_qualifying_quarters"
    assert len(json.dumps(row)) < DECISION_DAY_MAX_BYTES / 100
    bare = dr.build_decision_row("2026-03-02", {})
    assert bare["negative_import_quarters"] is None
    assert bare["reasons"]["negative_price_actions"] == "no_source"
    old = dr.decode_row({"date": "2026-01-01", "schema": 2})
    assert old["negative_price_actions"] is None


def test_rolling_windows_per_regime() -> None:
    def row(day, regime, n):
        return {
            "date": day,
            "regime": regime,
            "negative_import_quarters": n,
            "negative_export_quarters": 0,
            "negative_price_actions": {
                "charged_from_grid": {"quarters": n, "kwh": 1.0 * n, "eur": 0.5 * n}
            },
        }

    rows = [
        row("2026-03-01", "a", 1),
        row("2026-03-20", "a", 2),
        row("2026-03-30", "a", 3),
        row("2026-03-31", "b", 4),
        {"date": "2026-03-29", "regime": "a"},
    ]
    out = np_.rolling_negative_prices(rows)
    assert out["7d"]["a"]["negative_import_quarters"] == 3
    assert out["7d"]["a"]["days_without_data"] == 1
    assert out["30d"]["a"]["negative_import_quarters"] == 5
    assert out["30d"]["a"]["actions"]["charged_from_grid"]["eur"] == 2.5
    assert out["7d"]["b"]["actions"]["held"]["eur"] is None
    assert np_.rolling_negative_prices([]) == {"7d": {}, "30d": {}}


def test_report_reads_the_sample_mean_not_the_p1_integral() -> None:
    """AC-6: P1 differs from the mean (also in sign); the output stays the same."""
    mean_only = _q(export_price_eur_kwh=-0.05, grid_net_kwh=-2.0)
    with_p1 = _q(
        export_price_eur_kwh=-0.05,
        grid_net_kwh=0.3,
        grid_net_source="p1_integral",
        grid_net_sample_mean_kwh=-2.0,
    )
    assert _run([with_p1]) == _run([mean_only])
    assert _run([with_p1])["classes"]["exported_at_negative_price"]["kwh"] == 2.0


def test_old_rows_without_the_mean_key_fall_back_to_grid_net_kwh() -> None:
    """AC-6: rows stored before the new key keep working."""
    old = _q(export_price_eur_kwh=-0.05, grid_net_kwh=-2.0)
    assert "grid_net_sample_mean_kwh" not in old
    assert _run([old])["classes"]["exported_at_negative_price"]["kwh"] == 2.0


_SPEC = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.10,
    max_soc_frac=0.95,
    bands=(EfficiencyBand(5.0, 0.9, 0.9),),
)


def _estimated_day(soc=80.0):
    quarters = [
        _q(
            price=-0.10,
            planned_action="charge",
            price_estimated=True,
            planned_battery_kwh=2.0,
            quarter_start=f"2026-01-01T00:{15 * i:02d}:00",
            soc_start_pct=soc if i == 0 else None,
        )
        for i in range(4)
    ]
    return quarters, {f"q{i}": {"execution_gap": "not_executed"} for i in range(4)}


def test_estimated_only_not_executed_is_capped_by_the_soc_path() -> None:  # AC-3
    quarters, execution = _estimated_day()
    cls = _run(quarters, execution, _SPEC)["classes"]["estimated_only_not_executed"]
    assert cls["quarters"] == 4
    assert cls["kwh"] == pytest.approx(1.666667)
    assert cls["eur"] == pytest.approx(0.166667)
    assert cls["reason"] is None


def test_estimated_only_not_executed_unknown_cap_is_none_not_raw() -> None:  # AC-3
    quarters, execution = _estimated_day(soc=None)
    for spec in (_SPEC, None):
        out = _run(quarters, execution, spec)
        cls = out["classes"]["estimated_only_not_executed"]
        assert cls["quarters"] == 4
        assert cls["kwh"] is None and cls["eur"] is None
        assert cls["reason"] == "cap_unknown"


def test_decision_row_caps_estimated_only_through_the_battery_spec() -> None:  # AC-3
    quarters, execution = _estimated_day()
    sections = _sections({f"q{i}": q for i, q in enumerate(quarters)}, execution)
    row = dr.build_decision_row("2026-03-02", sections, None, {"battery_spec": _SPEC})
    cls = row["negative_price_actions"]["estimated_only_not_executed"]
    assert cls["kwh"] == pytest.approx(1.666667)
    assert cls["eur"] == pytest.approx(0.166667)
    bare = dr.build_decision_row("2026-03-02", sections)
    cls = bare["negative_price_actions"]["estimated_only_not_executed"]
    assert cls["kwh"] is None and cls["eur"] is None
    assert bare["reasons"]["negative_price_estimated_only_not_executed"] == (
        "cap_unknown"
    )
