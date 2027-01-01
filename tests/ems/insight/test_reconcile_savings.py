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
    assert "Not reconciled with the day rows" in content
    # The amount branch is the elif/else after the reconciliation branch.
    assert content.index("reconciliation_reason") < content.index("states('sensor.x')")


_BASE_ATTRS = {
    "window": "2026-12-15/2026-12-31",
    "days": 17,
    "friendly_name": "Besparing ten opzichte van een hele lange naam",
}


def _render(lang, state, attrs, key="savings_vs_self_consumption"):
    from jinja2 import Environment

    card = _savings_basis_card(
        lambda k: "sensor.x" if k == key else None, title_lookup(lang)
    )
    return (
        Environment()
        .from_string(card["content"])
        .render(states=lambda _e: state, state_attr=lambda _e, n: attrs.get(n))
    )


def test_card_ok_nl_short_label_euro_and_dutch_dates():
    out = _render("nl", "17.04", {**_BASE_ATTRS, "reconciliation_status": "ok"})
    assert out == (
        "**Besparing t.o.v. eigen verbruik:** "
        "€ 17,04 (15-12-2026 t/m 31-12-2026, 17 dagen)"
    )
    assert "EUR" not in out and "friendly" not in out and "hele lange naam" not in out


def test_card_ok_en_keeps_dot_and_iso_dates():
    out = _render("en", "17.04", {**_BASE_ATTRS, "reconciliation_status": "ok"})
    assert out == (
        "**Savings vs self-consumption:** € 17.04 (2026-12-15 to 2026-12-31, 17 days)"
    )


def test_card_net_return_uses_period_attributes_and_label():
    attrs = {"period": "2026-12-15/2026-12-31", "sealed_days": 17}
    out = _render("nl", "-3.5", attrs, key="net_return_after_wear")
    assert out == "**Netto na slijtage:** -€ 3,50 (15-12-2026 t/m 31-12-2026, 17 dagen)"


@pytest.mark.parametrize("state", ["unknown", "unavailable", "none", ""])
def test_card_no_value_nl(state):
    out = _render("nl", state, _BASE_ATTRS)
    assert out.endswith("Geen waarde of geen venster beschikbaar")
    assert "None" not in out


def test_card_missing_window_is_no_value():
    out = _render("nl", "1.0", {"days": 3})
    assert out.endswith("Geen waarde of geen venster beschikbaar")


def test_card_mismatch_with_missing_days_reason_nl():
    attrs = {
        **_BASE_ATTRS,
        "reconciliation_status": "mismatch",
        "reconciliation_reason": "no finance-day row figure for 2026-12-20",
    }
    out = _render("nl", "17.04", attrs)
    assert (
        out == "**Besparing t.o.v. eigen verbruik:** \u2013 Geen dagcijfers voor 20-12"
    )
    attrs["reconciliation_reason"] = (
        "no finance-day row figure for 2026-12-20, 2027-01-03"
    )
    out = _render("nl", "17.04", {**attrs, "reconciliation_status": "unavailable"})
    assert out.endswith("\u2013 Geen dagcijfers voor 20-12, 03-01")
    assert "finance" not in out and "17" not in out


def test_card_mismatch_generic_reason_nl_and_en():
    attrs = {
        **_BASE_ATTRS,
        "reconciliation_status": "mismatch",
        "reconciliation_reason": "sensor 12.07 EUR differs from day rows 5.20 EUR",
    }
    out = _render("nl", "12.07", attrs)
    assert out.endswith("\u2013 Niet afgestemd met de dagrijen")
    assert "EUR" not in out and "sensor" not in out
    assert _render("en", "12.07", attrs).endswith(
        "\u2013 Not reconciled with the day rows"
    )
    attrs["reconciliation_reason"] = None
    assert _render("nl", "12.07", attrs).endswith(
        "\u2013 Niet afgestemd met de dagrijen"
    )


def test_missing_days_reason_prefix_matches_sensor_text():
    from custom_components.alpha_ems_manager.dashboard.generator import (
        _SAVINGS_MISSING_PREFIX,
    )

    res = reconcile_savings(1.0, [_r("d1", 5.0, 3.0)], ["d1", "d2"])
    assert res["reason"].startswith(_SAVINGS_MISSING_PREFIX)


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


def _three_rows(bad_plain=False):
    bad = _r("d2", None, 1.0) if bad_plain else _r("d2", 2.0, None)
    return [_r("d1", 5.0, 3.0), bad, _r("d3", 4.0, 1.0)]


_DAYS = {"d1": 2.0, "d2": 9.0, "d3": 3.0}


def test_excluded_day_reconciled_over_included_days_ok():
    res = reconcile_savings(14.0, _three_rows(), ["d1", "d2", "d3"], day_savings=_DAYS)
    assert res["status"] == "ok" and res["reason"] is None
    assert res["excluded_dates"] == ["d2"] and res["excluded_count"] == 1
    assert res["dates"] == ["d1", "d2", "d3"] and res["days"] == 3
    assert res["sensor_eur"] == 14.0 and res["rows_eur"] == 5.0
    assert res["difference_eur"] == pytest.approx(0.0)


def test_excluded_day_mismatch_names_included_count():
    days = {"d1": 2.0, "d2": 9.0, "d3": 4.0}
    res = reconcile_savings(15.0, _three_rows(), ["d1", "d2", "d3"], day_savings=days)
    assert res["status"] == "mismatch"
    assert res["excluded_dates"] == ["d2"]
    assert res["difference_eur"] == pytest.approx(1.0)
    assert "over 2 days" in res["reason"]


def test_plain_none_is_excluded_like_actual_none():
    res = reconcile_savings(
        14.0, _three_rows(bad_plain=True), ["d1", "d2", "d3"], day_savings=_DAYS
    )
    assert res["status"] == "ok" and res["excluded_dates"] == ["d2"]


def test_excluded_without_day_savings_is_unavailable_with_dates():
    rows = [_r("d1", 5.0, 3.0), _r("d2", None, 1.0), _r("d3", 1.0, None)]
    res = reconcile_savings(1.0, rows, ["d1", "d2", "d3"])
    assert res["status"] == "unavailable"
    assert res["reason"] == "no finance-day row figure for d2, d3"
    assert res["excluded_dates"] == ["d2", "d3"] and res["excluded_count"] == 2


def test_every_day_excluded_is_unavailable():
    res = reconcile_savings(
        1.0, [_r("d1", None, None)], ["d1"], day_savings={"d1": 1.0}
    )
    assert res["status"] == "unavailable"
    assert res["reason"] == "no finance-day row figure for d1"


def test_included_date_missing_from_day_savings_is_unavailable():
    res = reconcile_savings(
        14.0, _three_rows(), ["d1", "d2", "d3"], day_savings={"d1": 2.0}
    )
    assert res["status"] == "unavailable"
    assert res["reason"] == "no finance-day row figure for d2"


def test_no_excluded_days_result_unchanged():
    res = reconcile_savings(
        3.0, [_r("d1", 5.0, 3.0), _r("d2", 2.0, 1.0)], ["d1", "d2"], day_savings={}
    )
    assert res["status"] == "ok" and res["rows_eur"] == 3.0
    assert res["excluded_dates"] == [] and res["excluded_count"] == 0


@pytest.mark.parametrize(
    ("sensor", "window"),
    [(None, ["a"]), (1.0, [])],
)
def test_excluded_fields_present_on_early_return_paths(sensor, window):
    res = reconcile_savings(sensor, [], window)
    assert res["status"] == "unavailable"
    assert res["excluded_dates"] == [] and res["excluded_count"] == 0


def test_runtime_excludes_day_without_net_cost_and_stays_ok(monkeypatch):
    from custom_components.alpha_ems_manager.ems.insight import (
        self_consumption_saving as scs,
    )
    import custom_components.alpha_ems_manager.sensor_provider as sp

    seen = {}
    orig = scs.reconcile_savings

    def spy(value, rows, window, **kw):
        seen["day_savings"] = kw.get("day_savings")
        return orig(value, rows, window, **kw)

    monkeypatch.setattr(scs, "reconcile_savings", spy)
    # Day 2 has no actual_net_cost_eur; day 1 saves 3 - 1 = 2.0 on both sides.
    rows = [_row("2026-12-01", 3.0, 1.0), _row("2026-12-02", 3.0, None)]
    coord = _runtime_coord(rows)
    monkeypatch.setattr(
        sp,
        "realised_savings_attributes",
        lambda c, k: {"dates": ["2026-12-01", "2026-12-02"]},
    )
    _seal_pass(coord, date(2026, 12, 3))
    res = coord._savings_reconciliation
    assert res["status"] == "ok"
    assert res["excluded_dates"] == ["2026-12-02"] and res["excluded_count"] == 1
    assert all(isinstance(v, float) for v in seen["day_savings"].values())
    assert set(seen["day_savings"]) == {"2026-12-01", "2026-12-02"}


def test_runtime_skips_days_without_saving_value(monkeypatch):
    from custom_components.alpha_ems_manager.ems.insight import (
        self_consumption_saving as scs,
    )

    seen = {}
    orig = scs.reconcile_savings
    monkeypatch.setattr(
        scs,
        "reconcile_savings",
        lambda v, r, w, **kw: seen.update(ds=kw["day_savings"]) or orig(v, r, w, **kw),
    )
    days = [
        _day("2026-12-01", 3.0, 0.0, 0.0, sc=1.0),
        _day("2026-12-02", 3.0, 0.0, 0.0, sc=None),
    ]
    coord = _coordinator(days, rows=[_row("2026-12-01", 3.0, 1.0)])
    coord._savings_reconciliation = None
    coord._savings_reconciliation_day = None
    AlphaEmsCoordinator._reconcile_savings_daily(coord, date(2026, 12, 3))
    assert seen["ds"] == {"2026-12-01": pytest.approx(2.0)}


def test_attributes_excluded_dates_capped_and_default():
    coord = _runtime_coord([])
    attrs = realised_savings_attributes(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    assert attrs["reconciliation_excluded_dates"] == []
    assert attrs["reconciliation_excluded_count"] == 0
    dates = [f"2026-12-{d:02d}" for d in range(1, 13)]
    coord._savings_reconciliation = {
        "status": "ok",
        "excluded_dates": dates,
        "excluded_count": 12,
    }
    attrs = realised_savings_attributes(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    assert attrs["reconciliation_excluded_dates"] == dates[-8:]
    assert attrs["reconciliation_excluded_count"] == 12
