"""Per-field gap counts and the closed gap-reason set (synthetic rows only)."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.insight import six_figures as sf
from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay

REG = "netting_2026"
STORED_REASONS = (
    "no_sensor",
    "statistics_gap",
    "counter_reset",
    "price_gap",
    "residual_inconsistent",
    "made_up_reason",
    "",
    None,
)


def _row(day: str, **fields) -> FinanceDay:
    reasons = fields.pop("reasons", {})
    row = FinanceDay(date=day, reasons=reasons)
    for k, v in fields.items():
        setattr(row, k, v)
    return row


def _rows() -> list[FinanceDay]:
    # 4 days: solar inputs present on 1, feed-in on 2, cash/wear on 3.
    return [
        _row(
            "2026-12-01",
            cash_saving_eur=1.0,
            wear_eur=0.1,
            export_revenue_eur=0.2,
            cost_no_solar_no_battery_eur=3.0,
            cost_without_battery_eur=2.0,
        ),
        _row("2026-12-02", cash_saving_eur=1.0, wear_eur=0.1, export_revenue_eur=0.2),
        _row("2026-12-03", cash_saving_eur=1.0, wear_eur=0.1),
        _row("2026-12-04"),
    ]


def test_missing_rows_counted_per_figure_and_field() -> None:
    counts = sf.field_gap_counts(_rows())
    assert counts["solar_benefit_eur"] == {
        "cost_no_solar_no_battery_eur": 3,
        "cost_without_battery_eur": 3,
    }
    assert counts["feed_in_revenue_eur"] == {"export_revenue_eur": 2}
    assert counts["net_return_eur"] == {"cash_saving_eur": 1, "wear_eur": 1}
    assert set(counts) == set(sf._FIGURES)


def test_counts_agree_with_days_used() -> None:
    rows = _rows()
    out = sf.six_figures(rows, lambda _d: REG, today=date(2026, 12, 31))
    block = out["lifetime"]["by_regime"][REG]
    for name, per_field in sf.field_gap_counts(rows).items():
        fig = block[name]
        assert fig["days_used"] >= len(rows) - sum(per_field.values())
        assert fig["days_used"] <= len(rows) - max(per_field.values())


@pytest.mark.parametrize("stored", STORED_REASONS)
def test_gap_code_is_always_in_the_closed_set(stored) -> None:
    row = _row("2026-12-01", reasons={"export_revenue_eur": stored})
    assert sf.gap_reason(row, ["export_revenue_eur"]) in sf.SIX_GAP_REASONS


def test_made_up_stored_reason_is_not_a_new_code() -> None:
    row = _row("2026-12-01", reasons={"export_revenue_eur": "made_up_reason"})
    code = sf.gap_reason(row, ["export_revenue_eur"])
    assert code == "field_not_recorded"
    fig = sf.six_figures([row], lambda _d: REG, today=date(2026, 12, 31))
    gaps = fig["lifetime"]["by_regime"][REG]["feed_in_revenue_eur"]["gap_reasons"]
    assert set(gaps) == set(sf.SIX_GAP_REASONS)
    assert "made_up_reason" not in gaps


def test_mapping_targets_only_closed_codes() -> None:
    assert set(sf._GAP_OF_STORED_REASON.values()) <= set(sf.SIX_GAP_REASONS)
    assert sf.SIX_GAP_REASONS == (
        "field_not_recorded",
        "measurement_gap",
        "source_missing",
    )


def test_cost_fields_are_never_rebuilt_and_stay_out() -> None:
    row = _row("2026-12-01", cash_saving_eur=1.0, wear_eur=0.1, stored_value_eur=0.5)
    out = sf.six_figures([row], lambda _d: REG, today=date(2026, 12, 31))
    block = out["lifetime"]["by_regime"][REG]
    for name in ("solar_benefit_eur", "ems_extra_eur", "feed_in_revenue_eur"):
        assert block[name]["value"] is None
        assert block[name]["days_used"] == 0
        assert block[name]["reconstructed_days"] == 0
        assert sum(block[name]["gap_reasons"].values()) == 1
    assert block["battery_benefit_eur"]["reconstructed_days"] == 1
