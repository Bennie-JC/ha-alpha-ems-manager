"""Finance cell source model: source, kind and closed reason codes."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.insight import finance_cells as fc
from custom_components.alpha_ems_manager.ems_runtime.missed import regime_of
from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
)


def _six(figure=None, scope_reason=None, regime="netting_2026"):
    block = {
        n: dict(figure or {"value": 1.0, "reason": None}) for n in SIX_FIGURE_NAMES
    }
    return {
        s: {"by_regime": {regime: block}, "reason": scope_reason}
        for s in SIX_FIGURE_SCOPES
    }


def _cells(six, regime="netting_2026"):
    return fc.build_cells(six, regime, SIX_FIGURE_SCOPES, SIX_FIGURE_NAMES)


@pytest.mark.parametrize("scope", SIX_FIGURE_SCOPES)
def test_scope_to_source_kind_table(scope: str) -> None:
    rows = [r for r in _cells(_six()) if r["scope"] == scope]
    assert [r["figure"] for r in rows] == list(SIX_FIGURE_NAMES)
    expected = (
        ("day report", "realised")
        if scope in ("day", "yesterday")
        else ("stored period", "realised")
    )
    assert all((r["source"], r["kind"]) == expected for r in rows)
    assert all(
        set(r) == {"scope", "figure", "value", "source", "kind", "reason_code"}
        for r in rows
    )
    assert all(r["value"] == 1.0 and r["reason_code"] is None for r in rows)


def test_theoretical_regime_gets_theoretical_kind(monkeypatch) -> None:
    assert frozenset() == fc.THEORETICAL_REGIMES
    monkeypatch.setattr(fc, "THEORETICAL_REGIMES", frozenset({"fake_regime"}))
    rows = _cells(_six(regime="fake_regime"), "fake_regime")
    assert {r["kind"] for r in rows if r["scope"] != "today"} == {"theoretical"}
    assert {r["kind"] for r in rows if r["scope"] == "today"} == {"provisional"}


def test_every_regime_is_classified() -> None:
    regimes = {regime_of(date(2026, 6, 1)), regime_of(date(2027, 6, 1))}
    assert regimes == {"netting_2026", "post_netting_2027"}
    for regime in regimes:
        assert fc.source_kind("day", regime)[1] == "realised"


def test_reason_codes_closed_set() -> None:
    names = SIX_FIGURE_NAMES
    cases = {
        "no sealed day of the current regime": "no_sealed_day",
        None: "no_value",
        "no value": "no_value",
        "something else": "unmapped",
        "missing_input:nonsense": "unmapped",
        "missing_input:wear_cost_eur": "missing_input:wear_cost_eur",
    }
    for reason, code in cases.items():
        assert fc.reason_code(reason, "bill_saving_eur", names) == code
    assert (
        fc.reason_code("no_input", "wear_cost_eur", names)
        == "missing_input:wear_cost_eur"
    )
    assert fc.reason_code("no_input", "bogus", names) == "unmapped"
    assert (
        fc.reason_code("no_input", "wear_cost_eur", names, scope_level=True)
        == "unmapped"
    )
    six = _six({"value": None, "reason": "missing input: wear_eur"})
    six["month"] = {"by_regime": {}, "reason": "weird"}
    six["year"] = {"by_regime": {}, "reason": "no sealed day in this period"}
    for r in _cells(six):
        code = r["reason_code"]
        assert code in fc.FINANCE_CELL_REASON_CODES or (
            code.startswith(fc.MISSING_INPUT_PREFIX)
            and code[len(fc.MISSING_INPUT_PREFIX) :] in SIX_FIGURE_NAMES
        )
        if r["scope"] == "month":
            assert code == "unmapped"
        if r["scope"] == "year":
            assert code == "no_sealed_day"
        if r["scope"] == "day":
            assert code == f"missing_input:{r['figure']}"


def test_today_cells_not_sealed_yet() -> None:
    rows = [r for r in _cells(_six()) if r["scope"] == "today"]
    assert [r["figure"] for r in rows] == list(SIX_FIGURE_NAMES)
    for r in rows:
        assert r["value"] is None
        assert (r["source"], r["kind"], r["reason_code"]) == (
            "sensor",
            "provisional",
            "not_sealed_yet",
        )


_TODAY = date(2026, 12, 5)


def _insight(**over):
    from datetime import datetime
    from types import SimpleNamespace

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    base = {
        "net_today": NetReturn(1.0, 2.0, -0.5, 0.3, 2.5),
        "net_today_reset": datetime(
            2026, 12, 5, 12, 0, tzinfo=dt_util.get_default_time_zone()
        ),
        "incomplete_minutes_today": 0,
    }
    return SimpleNamespace(**{**base, **over})


def _yesterday():
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    return datetime(2026, 12, 4, 12, 0, tzinfo=dt_util.get_default_time_zone())


def _today_rows(provisional, regime="netting_2026"):
    rows = fc.build_cells(
        _six(), regime, SIX_FIGURE_SCOPES, SIX_FIGURE_NAMES, provisional
    )
    return {r["figure"]: r for r in rows if r["scope"] == "today"}


def test_today_provisional_when_reliable() -> None:
    prov = fc.provisional_today(_insight(), False, _TODAY, regime_of(_TODAY))
    rows = _today_rows(prov)
    assert rows["bill_saving_eur"]["value"] == pytest.approx(3.0)
    assert rows["wear_cost_eur"]["value"] == pytest.approx(0.5)
    assert rows["net_return_eur"]["value"] == pytest.approx(2.5)
    for name in ("bill_saving_eur", "wear_cost_eur", "net_return_eur"):
        row = rows[name]
        assert (row["source"], row["kind"], row["reason_code"]) == (
            "sensor",
            "provisional",
            None,
        )
    # figures without a NetReturn equivalent stay empty
    assert rows["solar_benefit_eur"]["value"] is None
    assert rows["solar_benefit_eur"]["reason_code"] == "not_sealed_yet"


@pytest.mark.parametrize(
    ("insight", "no_soc"),
    [
        ({"net_today": None}, False),
        ({"net_today_reset": _yesterday()}, False),
        ({}, True),
        ({"incomplete_minutes_today": 31}, False),
    ],
)
def test_today_not_reliable_cases(insight, no_soc) -> None:
    prov = fc.provisional_today(_insight(**insight), no_soc, _TODAY, regime_of(_TODAY))
    assert prov is None
    for row in _today_rows(prov).values():
        assert row["value"] is None
        assert row["reason_code"] == "not_sealed_yet"


def test_today_reset_uses_local_date() -> None:
    from datetime import UTC, datetime

    from homeassistant.util import dt as dt_util

    local = datetime(2026, 12, 5, 23, 0, tzinfo=dt_util.get_default_time_zone())
    # In a zone behind UTC this instant is already the next UTC day.
    reset = local.astimezone(UTC)
    assert fc.provisional_today(
        _insight(net_today_reset=reset),
        False,
        _TODAY,
        "netting_2026",
        dt_util.get_default_time_zone(),
    )


def test_today_incomplete_minutes_published() -> None:
    prov = fc.provisional_today(
        _insight(incomplete_minutes_today=30), False, _TODAY, regime_of(_TODAY)
    )
    assert prov["incomplete_minutes"] == 30
    assert all(r["incomplete_minutes"] == 30 for r in _today_rows(prov).values())
    rows = fc.build_cells(
        _six(), "netting_2026", SIX_FIGURE_SCOPES, SIX_FIGURE_NAMES, prov
    )
    assert all("incomplete_minutes" not in r for r in rows if r["scope"] != "today")
