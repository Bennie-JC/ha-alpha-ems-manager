"""Gap reasons and the read-only net-result rebuild (synthetic rows)."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.ems.insight.day_history import (
    REASON_RECONSTRUCTED,
    FinanceDay,
    reconstruct_net_result,
)
from custom_components.alpha_ems_manager.ems.insight.six_figures import (
    SIX_GAP_REASONS,
    six_figures,
)

REG = "netting_2026"


def _row(day: str, **kw) -> FinanceDay:
    base = {"cash_saving_eur": 1.0, "wear_eur": 0.25, "stored_value_eur": 0.5}
    base.update(kw)
    reasons = base.pop("reasons", {})
    row = FinanceDay(date=day, reasons=reasons)
    for k, v in base.items():
        setattr(row, k, v)
    return row


def _lifetime(rows, **kw):
    out = six_figures(rows, lambda _d: REG, today=date(2026, 12, 31), **kw)
    return out["lifetime"]["by_regime"][REG]


def test_every_left_out_day_gets_one_closed_code_and_range() -> None:
    rows = [
        _row(
            "2026-12-01",
            export_revenue_eur=None,
            reasons={"export_revenue_eur": "no_sensor"},
        ),
        _row(
            "2026-12-02",
            export_revenue_eur=None,
            reasons={"export_revenue_eur": "statistics_gap"},
        ),
        _row("2026-12-03", export_revenue_eur=None),
        _row("2026-12-04", export_revenue_eur=None, reasons={"x": "other"}),
        _row("2026-12-05", export_revenue_eur=0.3),
    ]
    fig = _lifetime(rows)["feed_in_revenue_eur"]
    assert fig["days_used"] == 1
    assert fig["missing_first"] == "2026-12-01"
    assert fig["missing_last"] == "2026-12-04"
    assert set(fig["gap_reasons"]) == set(SIX_GAP_REASONS)
    assert fig["gap_reasons"] == {
        "field_not_recorded": 2,
        "measurement_gap": 1,
        "source_missing": 1,
    }
    assert sum(fig["gap_reasons"].values()) == len(rows) - fig["days_used"]


def test_complete_figure_has_no_gap() -> None:
    fig = _lifetime([_row("2026-12-01")])["net_return_eur"]
    assert fig["missing_first"] is None and fig["missing_last"] is None
    assert sum(fig["gap_reasons"].values()) == 0


def test_all_missing_figure_still_names_the_range() -> None:
    fig = _lifetime([_row("2026-12-01"), _row("2026-12-02")])["solar_benefit_eur"]
    assert fig["value"] is None and fig["days_used"] == 0
    assert (fig["missing_first"], fig["missing_last"]) == ("2026-12-01", "2026-12-02")


def test_net_result_rebuilt_read_only_and_flagged() -> None:
    raw = _row("2026-12-01", net_result_eur=None)
    rebuilt = reconstruct_net_result(raw)
    assert raw.net_result_eur is None and raw.reasons == {}
    assert rebuilt.net_result_eur == 1.25
    assert rebuilt.reasons["net_result_eur"] == REASON_RECONSTRUCTED
    fig = _lifetime([raw])["battery_benefit_eur"]
    assert fig["value"] == 1.25
    assert fig["days_used"] == 1 and fig["reconstructed_days"] == 1


def test_net_result_not_invented_when_a_part_is_missing() -> None:
    raw = _row("2026-12-01", net_result_eur=None, stored_value_eur=None)
    assert reconstruct_net_result(raw) is raw
    fig = _lifetime([raw])["battery_benefit_eur"]
    assert fig["value"] is None and fig["reconstructed_days"] == 0


def test_stored_net_result_is_kept() -> None:
    raw = _row("2026-12-01", net_result_eur=9.0)
    assert reconstruct_net_result(raw) is raw
    assert _lifetime([raw])["battery_benefit_eur"]["reconstructed_days"] == 0


def test_unrebuildable_net_result_reports_a_gap_code() -> None:
    raw = _row("2026-12-01", net_result_eur=None, stored_value_eur=None)
    fig = _lifetime([raw])["battery_benefit_eur"]
    assert fig["gap_reasons"]["field_not_recorded"] == 1
    assert sum(fig["gap_reasons"].values()) == 1
    assert fig["missing_first"] == "2026-12-01"
