"""Day-row export against quarter-history export (#4875). Invented data only."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    history_entry,
)
from tests.ems.insight.test_evidence_sections import _trace

DAY = "2030-01-10"


def _quarters(nets: list[float | None]) -> list[dict[str, Any]]:
    """Real ``history_entry`` rows; None gives a sample-mean-only quarter."""
    rows = []
    for net in nets:
        if net is None:
            rows.append(history_entry(_trace(measured_grid_kw=-0.4)))
        else:
            rows.append(history_entry(_trace(), grid_p1_net_kwh=net))
    return rows


def _day_row_export(quarter_imports_exports: list[tuple[float, float]]) -> float:
    """The day row export is the sum of the exports of the P1 flows."""
    return sum(e for _, e in quarter_imports_exports)


def _block(quarters, export):
    store = SimpleNamespace(
        get_day=lambda d: {"quarter_history": {"quarters": quarters}}
    )
    coord = SimpleNamespace(evidence_store=store)
    rows = [encode_row(FinanceDay(date=DAY, export_kwh=export))]
    return diag._quarter_history_vs_day_row_block(coord, {"rows": rows})


def test_netting_and_coverage_reproduce_the_mismatch() -> None:
    # (import, export) per quarter from one input: quarter 2 has both.
    flows = [(0.0, 0.5), (0.3, 0.4), (0.2, 0.0), (0.0, 0.0)]
    row_export = _day_row_export(flows)  # 0.9
    # Quarters 0-2 are P1 integrals; quarter 3 has no integral and no samples.
    nets = [i - e for i, e in flows[:3]]
    quarters = [*_quarters(nets), history_entry(_trace(measured_grid_kw=None))]
    day = _block(quarters, row_export)["days"][0]
    assert day["row_export_kwh"] == 0.9
    assert day["quarters_covered"] == 3
    assert day["basis"] == "p1_integral"
    # Netting: quarter 1 shows -0.1 instead of 0.4 export.
    assert day["quarter_export_kwh"] == 0.6
    assert day["difference_kwh"] == 0.3


def test_documented_relation_netted_quarter_export_never_exceeds_row_when_p1() -> None:
    flows = [(0.0, 0.25), (0.1, 0.35), (0.5, 0.0)]
    quarters = _quarters([i - e for i, e in flows])
    day = _block(quarters, _day_row_export(flows))["days"][0]
    assert day["quarters_covered"] == 3
    assert day["quarter_export_kwh"] <= day["row_export_kwh"]
    assert day["difference_kwh"] >= 0


def test_sample_mean_quarters_are_named_in_basis() -> None:
    quarters = _quarters([-0.2, None])
    day = _block(quarters, 0.5)["days"][0]
    assert day["basis"] == "p1_integral+sample_mean"
    assert day["quarters_covered"] == 2
    assert day["quarter_export_kwh"] == 0.3  # 0.2 integral + 0.1 sample mean


def test_missing_values_are_none_with_reason_never_zero() -> None:
    store = SimpleNamespace(get_day=lambda d: None)
    rows = [encode_row(FinanceDay(date=DAY))]
    out = diag._quarter_history_vs_day_row_block(
        SimpleNamespace(evidence_store=store), {"rows": rows}
    )["days"][0]
    assert out["quarter_export_kwh"] is None
    assert out["quarters_reason"] == "no_quarter_history"
    assert out["row_export_kwh"] is None
    assert out["row_export_reason"] == "no_row_value"
    assert out["difference_kwh"] is None
    assert (
        diag._quarter_history_vs_day_row_block(
            SimpleNamespace(evidence_store=None), {"rows": []}
        )["reason"]
        == "no_finance_rows"
    )


async def test_report_carries_the_block(hass, setup_integration) -> None:
    """Through the real call site: the attach in the diagnostics report."""
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    coordinator = setup_integration.runtime_data
    rows = [encode_row(FinanceDay(date=DAY, export_kwh=0.9))]
    coordinator.finance_day_store = SimpleNamespace(
        rows=lambda: list(rows), period_records=lambda: {}
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    (day,) = payload["finance_days"]["quarter_history_vs_day_row"]["days"]
    assert day["date"] == DAY
    assert day["row_export_kwh"] == 0.9
    assert set(day) >= {
        "quarters_covered",
        "quarter_export_kwh",
        "row_export_kwh",
        "basis",
    }
