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
