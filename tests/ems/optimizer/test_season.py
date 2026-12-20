"""Season resolver: winter or summer by date and the PV outlook (#2200)."""

from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import season
from custom_components.alpha_ems_manager.ems.optimizer.season import resolve_season


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 10, 1), "winter"),
        (date(2027, 3, 31), "winter"),
        (date(2026, 12, 1), "winter"),
        (date(2027, 4, 1), "summer"),
        (date(2026, 9, 30), "summer"),
    ],
)
def test_date_rule_without_pv_share(day, expected):
    assert resolve_season(day, None) == expected


@pytest.mark.parametrize("month", [4, 9])
def test_shoulder_month_follows_the_pv_share(month):
    day = date(2026, month, 15)
    assert resolve_season(day, 0.3) == "winter"
    assert resolve_season(day, 0.5) == "summer"
    assert resolve_season(day, season.PV_SHARE_THRESHOLD) == "summer"
    assert season.PV_SHARE_THRESHOLD == 0.4


@pytest.mark.parametrize("month", [3, 10])
def test_shoulder_month_winter_half_stays_winter(month):
    day = date(2026, month, 15)
    assert resolve_season(day, 0.3) == "winter"
    assert resolve_season(day, 0.5) == "winter"


@pytest.mark.parametrize("month", [1, 2, 5, 6, 7, 8, 11, 12])
@pytest.mark.parametrize("share", [0.0, 0.3, 0.5, 1.0, None])
def test_outside_shoulder_months_the_share_never_matters(month, share):
    day = date(2026, month, 15)
    assert resolve_season(day, share) == resolve_season(day, None)


def test_season_module_imports_no_home_assistant():
    tree = ast.parse(Path(season.__file__).read_text(encoding="utf-8"))
    names = [
        n.module if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [n])
    ]
    assert not [x for x in names if x and "homeassistant" in x]


# --- share computation in the runner ---

TODAY = date(2026, 4, 10)


def _fc(*values, available=True):
    return SimpleNamespace(intervals=list(values), available=available)


def _view(forecasts):
    return SimpleNamespace(today=TODAY, pv_forecasts=forecasts)


def test_share_is_tomorrow_over_the_best_day():
    # #3130: the day+2 series is fetched for other consumers, but the share
    # only compares today and tomorrow, so the best day is today (2.0), not
    # day+2 (5.0): 1.0 / 2.0.
    view = _view(
        {
            TODAY: _fc(2.0, 2.0),
            TODAY + timedelta(days=1): _fc(1.0, 1.0),
            TODAY + timedelta(days=2): _fc(5.0, 5.0),
        }
    )
    assert ems_runner._pv_share(view) == pytest.approx(0.5)


def test_share_is_none_without_tomorrow_or_with_zero_best():
    assert ems_runner._pv_share(_view({TODAY: _fc(2.0)})) is None
    gone = _fc(1.0, available=False)
    assert ems_runner._pv_share(_view({TODAY + timedelta(days=1): gone})) is None
    zero = {TODAY + timedelta(days=1): _fc(0.0, 0.0)}
    assert ems_runner._pv_share(_view(zero)) is None
    holes = {TODAY + timedelta(days=1): _fc(1.0, None)}
    assert ems_runner._pv_share(_view(holes)) is None


def test_snapshot_builder_passes_the_share_to_the_resolver(monkeypatch):
    from ... import test_ems_shadow_runner as shadow
    from ...test_ems_price_fill import TARIFF
    from ...test_ems_shadow_runner import CONFIG_FIELDS, NOW

    seen = []
    monkeypatch.setattr(ems_runner, "_pv_share", lambda view: 0.25)

    def spy(day, share):
        seen.append((day, share))
        return "summer"

    monkeypatch.setattr(ems_runner, "resolve_season", spy)
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    view = shadow._view()
    snap = ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), NOW, view)
    assert seen == [(view.today, 0.25)]
    assert snap.strategy_season == "summer"
