"""Runtime reconciliation of the savings_vs_self_consumption figure (#5240)."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
)
from custom_components.alpha_ems_manager.dashboard.generator import (
    _savings_basis_card,
)
from custom_components.alpha_ems_manager.dashboard.titles import title_lookup
from custom_components.alpha_ems_manager.ems.insight.self_consumption_saving import (
    reconcile_savings,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    SAVINGS_SELF_CONSUMPTION_KEY,
    realised_savings_attributes,
)
from tests.test_realised_savings import _coordinator, _day, _row


def _r(d, plain, real):
    return SimpleNamespace(
        date=d, plain_self_consumption_cost_eur=plain, actual_net_cost_eur=real
    )


@pytest.mark.parametrize(
    ("sensor", "rows", "window", "status", "diff"),
    [
        (3.0, [_r("d1", 5.0, 3.0), _r("d2", 2.0, 1.0)], ["d1", "d2"], "ok", 0.0),
        (3.005, [_r("d1", 5.0, 3.0), _r("d2", 2.0, 1.0)], ["d1", "d2"], "ok", 0.005),
        (12.07, [_r("d1", 5.0, 0.8)], ["d1"], "mismatch", 7.87),
        (None, [_r("d1", 5.0, 3.0)], ["d1"], "unavailable", None),
        (1.0, [_r("d1", 5.0, 3.0)], [], "unavailable", None),
        (1.0, [_r("d1", 5.0, 3.0)], ["d1", "d2"], "unavailable", None),
        (1.0, [_r("d1", None, 3.0)], ["d1"], "unavailable", None),
    ],
)
def test_reconcile_table(sensor, rows, window, status, diff):
    res = reconcile_savings(sensor, rows, window)
    assert res["status"] == status
    if diff is None:
        assert res["difference_eur"] is None and res["reason"]
    else:
        assert res["difference_eur"] == pytest.approx(diff)


def test_reconcile_mismatch_lists_both_figures_and_day_set():
    res = reconcile_savings(12.07, [_r("a", 5.0, 0.8), _r("b", 1.0, 0.0)], ["a", "b"])
    assert res["status"] == "mismatch"
    assert res["sensor_eur"] == 12.07 and res["rows_eur"] == 5.2
    assert res["dates"] == ["a", "b"] and res["days"] == 2


def _seal_pass(coord, today):
    """The real seal pass with nothing to seal, then the daily reconciliation."""
    coord.store = SimpleNamespace(days={}, schedule_save=lambda: None)
    coord.history = SimpleNamespace()
    coord._seal_candidates = lambda *_: []
    coord._last_seal_attempt_at = None
    plan = SimpleNamespace(state=None)
    # backfill_ledger_rows is a no-op on this stub coordinator.
    import custom_components.alpha_ems_manager.coordinator as mod

    orig = mod.backfill_ledger_rows
    mod.backfill_ledger_rows = lambda _c: None
    try:
        asyncio.run(AlphaEmsCoordinator.async_seal_finalizable_days(coord, plan, today))
    finally:
        mod.backfill_ledger_rows = orig


def _runtime_coord(rows):
    days = [
        _day("2026-12-01", 3.0, 0.0, 0.0, sc=1.0),
        _day("2026-12-02", 3.0, 0.0, 0.0, sc=1.0),
    ]
    coord = _coordinator(days, rows=rows)
    coord._savings_reconciliation = None
    coord._savings_reconciliation_day = None
    coord._reconcile_savings_daily = lambda t: (
        AlphaEmsCoordinator._reconcile_savings_daily(coord, t)
    )
    return coord


def test_runtime_seal_pass_flags_mismatch_and_hides_amount():
    # Sensor: 2 days x (3 - 1) = 4.0; rows say 2 + 2 days of 0.5 = 1.0.
    rows = [_row("2026-12-01", 1.5, 1.0), _row("2026-12-02", 1.5, 1.0)]
    coord = _runtime_coord(rows)
    _seal_pass(coord, date(2026, 12, 3))
    res = coord._savings_reconciliation
    assert res["status"] == "mismatch"
    assert res["dates"] == ["2026-12-01", "2026-12-02"]
    attrs = realised_savings_attributes(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    assert attrs["reconciliation_status"] == "mismatch"
    assert attrs["reconciliation_reason"]
    # Once per day: a second pass the same day keeps the stored result.
    coord._savings_reconciliation_day = "2026-12-03"
    coord._savings_reconciliation = {"status": "sentinel"}
    _seal_pass(coord, date(2026, 12, 3))
    assert coord._savings_reconciliation == {"status": "sentinel"}


def test_runtime_seal_pass_ok_when_figures_match():
    rows = [_row("2026-12-01", 3.0, 1.0), _row("2026-12-02", 3.0, 1.0)]
    coord = _runtime_coord(rows)
    _seal_pass(coord, date(2026, 12, 3))
    assert coord._savings_reconciliation["status"] == "ok"
    attrs = realised_savings_attributes(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    assert attrs["reconciliation_status"] == "ok"
    assert attrs["days_used"] == 2


def test_card_template_shows_amount_only_when_reconciled():
    card = _savings_basis_card(
        lambda k: "sensor.x" if k == "savings_vs_self_consumption" else None,
        title_lookup("en"),
    )
    content = card["content"]
    assert "reconciliation_status" in content
    assert "['mismatch', 'unavailable']" in content
    assert "Not shown, not reconciled" in content
    # The amount branch is the elif/else after the reconciliation branch.
    assert content.index("reconciliation_reason") < content.index("states('sensor.x')")


def test_skip_reason_no_finance_day_rows_then_cleared_on_success(monkeypatch):
    import custom_components.alpha_ems_manager.sensor_provider as sp

    coord = _runtime_coord([_row("2026-12-01", 3.0, 1.0), _row("2026-12-02", 3.0, 1.0)])
    coord._savings_reconciliation_skip = None
    monkeypatch.setattr(sp, "finance_day_rows", lambda _c: None)
    _seal_pass(coord, date(2026, 12, 3))
    assert coord._savings_reconciliation_skip == "no_finance_day_rows"
    assert coord._savings_reconciliation is None
    monkeypatch.undo()
    _seal_pass(coord, date(2026, 12, 3))
    assert coord._savings_reconciliation["status"] == "ok"
    assert coord._savings_reconciliation_skip is None


def test_skip_reason_check_failed_stores_type_name_only(monkeypatch):
    import custom_components.alpha_ems_manager.sensor_provider as sp

    coord = _runtime_coord([])
    coord._savings_reconciliation_skip = None

    def boom(_c):
        raise ValueError("secret detail")

    monkeypatch.setattr(sp, "finance_day_rows", boom)
    _seal_pass(coord, date(2026, 12, 3))
    assert coord._savings_reconciliation_skip == "check_failed:ValueError"
