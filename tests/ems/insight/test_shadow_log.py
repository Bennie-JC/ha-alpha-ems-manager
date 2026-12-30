"""Pure shadow log row builder and summary (synthetic values only)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.insight.shadow_log import (
    build_row,
    expand,
    summarise,
    valid_row,
)

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)


def test_known_inputs_fill_every_value() -> None:
    row = build_row(T0, "boiler", 0.5, 0.75, 0.2)
    assert row["r"] is None and valid_row(row)
    out = expand(row)
    assert out["would_kw"] == pytest.approx(2.0)
    assert out["would_cost_eur"] == pytest.approx(0.1)
    assert out["actual_cost_eur"] == pytest.approx(0.15)
    assert out["delta_kwh"] == pytest.approx(0.25)
    assert out["delta_eur"] == pytest.approx(0.05)


@pytest.mark.parametrize(
    ("args", "reason", "none_fields"),
    [
        (
            (None, 0.5, 0.2),
            "no_plan",
            {"would_kw", "would_cost_eur", "delta_kwh", "delta_eur"},
        ),
        (
            (0.5, None, 0.2),
            "no_measured_series",
            {"actual_cost_eur", "delta_kwh", "delta_eur"},
        ),
        (
            (0.5, 0.5, None),
            "no_prices",
            {"would_cost_eur", "actual_cost_eur", "delta_eur"},
        ),
    ],
)
def test_unknown_input_is_none_with_reason_never_zero(
    args, reason, none_fields
) -> None:
    row = build_row(T0, "boiler", *args)
    assert row["r"] == reason
    out = expand(row)
    for name in none_fields:
        assert out[name] is None
    assert 0 not in [row["wk"], row["ak"], row["p"]]


def test_several_unknowns_join_in_fixed_order_and_bad_values_are_unknown() -> None:
    row = build_row(T0, "boiler", float("nan"), True, None)
    assert (row["wk"], row["ak"], row["p"]) == (None, None, None)
    assert row["r"] == "no_plan,no_measured_series,no_prices"


def test_a_known_zero_stays_zero() -> None:
    out = expand(build_row(T0, "boiler", 0.0, 0.0, 0.2))
    assert out["delta_kwh"] == 0.0 and out["would_cost_eur"] == 0.0


def test_summarise_counts_unknowns_days_and_keeps_last_eight() -> None:
    rows = [
        build_row(
            datetime(2030, 1, 1 + i // 4, (i % 4) * 6, tzinfo=UTC),
            "boiler",
            None if i == 0 else 0.1,
            0.1,
            None if i < 2 else 0.2,
        )
        for i in range(12)
    ]
    out = summarise(rows, 14.0)
    assert out["entries"] == 12 and out["days_covered"] == 3
    assert out["unknown"] == {"no_plan": 1, "no_prices": 2}
    assert out["retention_days_effective"] == 14.0
    assert len(out["recent"]) == 8
    assert (
        out["recent"][-1]["quarter_start_utc"] > out["recent"][0]["quarter_start_utc"]
    )


def test_ev_q_is_the_last_component_and_a_valid_row() -> None:
    from custom_components.alpha_ems_manager.ems.insight import shadow_log

    assert shadow_log.COMPONENT_EV_QUARTER == "ev_q"
    assert shadow_log.COMPONENTS[-1] == "ev_q"
    assert shadow_log.COMPONENTS[:3] == ("ev", "climate", "boiler")
    row = build_row(T0, "ev_q", 0.5, 0.4, 0.2)
    assert valid_row(row) and row["c"] == "ev_q"
    unknown = build_row(T0, "ev_q", None, None, 0.2)
    assert unknown["wk"] is None and unknown["ak"] is None and valid_row(unknown)


# --- simultaneity fields of boiler rows (#4906) ----------------------------


def _sim(**kw):
    base = {
        "ev_charging": True,
        "battery_grid_charging": False,
        "grid_peak_kw": 12.0,
        "connection_limit_kw": 11.0,
    }
    return {**base, **kw}


def test_boiler_row_carries_simultaneity_fields_and_expands_them() -> None:
    row = build_row(T0, "boiler", 0.5, 0.4, 0.2, simultaneity=_sim())
    assert (row["ev"], row["bgc"], row["gp"], row["ocl"]) == (True, False, 12.0, True)
    assert valid_row(row)
    out = expand(row)
    assert out["ev_charging"] is True
    assert out["battery_grid_charging"] is False
    assert out["grid_peak_kw"] == 12.0
    assert out["over_connection_limit"] is True


def test_over_connection_limit_is_null_without_limit_or_peak() -> None:
    no_limit = build_row(
        T0, "boiler", 0.5, 0.4, 0.2, simultaneity=_sim(connection_limit_kw=None)
    )
    no_peak = build_row(
        T0, "boiler", 0.5, 0.4, 0.2, simultaneity=_sim(grid_peak_kw=None)
    )
    assert no_limit["ocl"] is None and no_limit["gp"] == 12.0
    assert no_peak["ocl"] is None and no_peak["gp"] is None
    under = build_row(T0, "boiler", 0.5, 0.4, 0.2, simultaneity=_sim(grid_peak_kw=5.0))
    assert under["ocl"] is False


def test_legacy_boiler_row_loads_with_new_fields_null() -> None:
    legacy = {"q": 1, "c": "boiler", "wk": 0.5, "ak": 0.4, "p": 0.2, "r": None}
    assert valid_row(legacy)
    out = expand(legacy)
    assert out["ev_charging"] is out["battery_grid_charging"] is None
    assert out["grid_peak_kw"] is out["over_connection_limit"] is None
    old_keys = {k for k in out if not k.startswith(("ev_", "batt", "grid_", "over"))}
    assert old_keys == set(expand({**legacy, "c": "climate"}))


def test_other_components_and_rows_without_simultaneity_are_unchanged() -> None:
    row = build_row(T0, "boiler", 0.5, 0.4, 0.2)
    assert not {"ev", "bgc", "gp", "ocl"} & set(row)
    assert "ev_charging" not in expand(build_row(T0, "climate", 1, 1, 1, room="a"))


def test_bad_simultaneity_values_are_invalid_or_null() -> None:
    row = build_row(T0, "boiler", 0.5, 0.4, 0.2, simultaneity=_sim(ev_charging=1))
    assert row["ev"] is None
    assert not valid_row({**row, "bgc": "yes"})
    assert not valid_row({**row, "gp": "x"})
