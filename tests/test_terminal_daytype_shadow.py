"""Day-type shadow of the terminal slope (#5573), option terminal_daytype_shadow.

Mode: shadow (default off). The plan never reads the shadow figures; only
``plan_terminal_detail`` does. Fixtures use synthetic prices only.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.snapshot import terminal_detail
from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
    daytype_shadow_prices,
)
from custom_components.alpha_ems_manager.storage import day_type_of

from .test_ems_bridge_terminal import _problem, _snap
from .test_ems_pv_wiring import DAY2, NOW, _day2, _view
from .test_ems_shadow_runner import _view as _base_view

TZ = ZoneInfo("Europe/Amsterdam")
FRIDAY = date(2027, 3, 5)  # a Friday, no public holiday nearby
WEEKDAY_EUR, WEEKEND_EUR = 0.30, 0.15


def _kind(day: date) -> str:
    return day_type_of(day)


def _history(first_day: date, days: int, skip=(), price=None):
    """Quarter prices (UTC start) of ``days`` local days, weekend cheaper."""
    out: dict[datetime, float] = {}
    for n in range(days):
        day = first_day + timedelta(days=n)
        if day in skip:
            continue
        value = (
            price(day)
            if price
            else WEEKEND_EUR
            if _kind(day) == "weekend"
            else WEEKDAY_EUR
        )
        midnight = datetime(day.year, day.month, day.day, tzinfo=TZ)
        for q in range(96):
            out[(midnight + timedelta(minutes=15 * q)).astimezone(UTC)] = value
    return out


HISTORY = _history(FRIDAY - timedelta(days=14), 14)  # Fri 19-2 .. Thu 4-3
# Outlook window Friday 12:00 - Saturday 12:00; the expensive evening is Friday.
FIRST = datetime(2027, 3, 5, 12, 0, tzinfo=TZ)
IMPORTS = [0.20] * 16 + [0.60] * 16 + [0.20] * 64


def _dates(first: datetime, n: int = 96) -> list[date]:
    return [(first + timedelta(minutes=15 * i)).astimezone(TZ).date() for i in range(n)]


def test_ratio_is_picked_per_step_not_once_from_now() -> None:
    per_step = daytype_shadow_prices(IMPORTS, _dates(FIRST), HISTORY, TZ, _kind)
    once = daytype_shadow_prices(IMPORTS, [FIRST.date()] * 96, HISTORY, TZ, _kind)
    assert per_step.reason is None and once.reason is None
    # Friday steps (weekday -> Saturday weekend) are halved, Saturday steps
    # (weekend -> Sunday weekend) stay as they are.
    assert per_step.prices[20] == pytest.approx(0.60 * 0.5)
    assert per_step.prices[60] == pytest.approx(0.20)
    assert (per_step.proxy, per_step.target) == ("mixed", "weekend")
    # One type picked from now (Friday) would halve every step.
    assert once.prices[60] == pytest.approx(0.10)
    assert per_step.prices != once.prices


def test_insufficient_history_gives_null_and_does_not_raise() -> None:
    # Only one complete weekend day in the history.
    thin = _history(date(2027, 2, 26), 3)  # Fri, Sat, Sun
    thin = {
        k: v for k, v in thin.items() if k.astimezone(TZ).date() != date(2027, 2, 28)
    }
    res = daytype_shadow_prices(IMPORTS, _dates(FIRST), thin, TZ, _kind)
    assert res.prices is None
    assert res.reason == "insufficient_history"
    empty = daytype_shadow_prices(IMPORTS, _dates(FIRST), {}, TZ, _kind)
    assert empty.reason == "insufficient_history"


def test_incomplete_days_do_not_count() -> None:
    cut = {k: v for k, v in HISTORY.items() if k.astimezone(TZ).hour != 3}
    res = daytype_shadow_prices(IMPORTS, _dates(FIRST), cut, TZ, _kind)
    assert res.reason == "insufficient_history"


def test_non_positive_proxy_mean_is_invalid_history() -> None:
    hist = _history(FRIDAY - timedelta(days=14), 14, price=lambda d: 0.0)
    res = daytype_shadow_prices(IMPORTS, _dates(FIRST), hist, TZ, _kind)
    assert res.prices is None and res.reason == "invalid_history"
    bad = dict(HISTORY)
    bad[next(iter(bad))] = "x"
    assert daytype_shadow_prices(IMPORTS, _dates(FIRST), bad, TZ, _kind).reason == (
        "invalid_history"
    )


def _outlook(**kw):
    view = dataclasses.replace(
        _view(), price_history=HISTORY, pv_forecasts={DAY2: _day2()}
    )
    series = ems_runner._make(NOW, NOW, [0.2] * 192)
    first = FIRST - timedelta(minutes=15 * 96)  # plan start: imports are 192 long
    return ems_runner._later_outlook(
        view,
        series,
        [0.20] * 96 + IMPORTS,
        [0.05] * 192,
        False,
        first=first,
        tz=TZ,
        **kw,
    )


def test_outlook_without_option_has_no_shadow_fields() -> None:
    out = _outlook()
    assert out.shadow_import_prices is None
    assert out.daytype_proxy is None and out.shadow_reason is None
    assert _outlook(daytype_shadow=False) == out


def test_outlook_with_option_carries_scaled_prices_per_step() -> None:
    out = _outlook(daytype_shadow=True)
    assert out.import_prices == tuple(IMPORTS)
    assert out.shadow_import_prices[20] == pytest.approx(0.30)
    assert out.shadow_import_prices[60] == pytest.approx(0.20)
    assert out.shadow_reason is None


def test_outlook_without_start_has_reason_no_start() -> None:
    view = dataclasses.replace(_base_view(), price_history=HISTORY)
    view = dataclasses.replace(view, pv_forecasts={DAY2: _day2()})
    out = ems_runner._later_outlook(
        view,
        ems_runner._make(NOW, NOW, [0.2] * 192),
        [0.2] * 192,
        [0.05] * 192,
        False,
        daytype_shadow=True,
    )
    assert out.shadow_reason == "no_start"
    assert out.shadow_import_prices is None


def _bridge_detail(outlook, end=1.0):
    p = _problem(_snap(later_outlook=outlook))
    return p, dict(
        terminal_detail(
            p.terminal,
            end,
            0.0,
            p.terminal_basis,
            p.terminal_outlook,
            p.terminal_shadow,
        )
    )


def test_saturday_end_shadow_slope_below_current_and_value_delta_negative() -> None:
    out = _outlook(daytype_shadow=True)
    p, d = _bridge_detail(out, end=5.0)
    assert d["daytype_proxy"] == "mixed" and d["daytype_target"] == "weekend"
    assert d["shadow_slope_eur_kwh"] < p.terminal.slopes_eur_kwh[0]
    assert d["shadow_slope_delta_eur_kwh"] < 0
    assert d["shadow_value_delta_eur"] == pytest.approx(
        d["shadow_slope_delta_eur_kwh"] * 5.0
    )
    assert d["shadow_value_delta_eur"] < 0
    assert d["shadow_reason"] is None


def test_option_off_fields_are_null() -> None:
    p, d = _bridge_detail(_outlook())
    assert p.terminal_shadow is None
    for key in (
        "daytype_proxy",
        "daytype_target",
        "shadow_slope_eur_kwh",
        "shadow_slope_delta_eur_kwh",
        "shadow_value_delta_eur",
        "shadow_reason",
    ):
        assert d[key] is None


def test_thin_history_is_null_with_reason_through_the_bridge() -> None:
    view = dataclasses.replace(_view(), price_history={}, pv_forecasts={DAY2: _day2()})
    out = ems_runner._later_outlook(
        view,
        ems_runner._make(NOW, NOW, [0.2] * 192),
        [0.3] * 192,
        [0.05] * 192,
        False,
        daytype_shadow=True,
        first=FIRST - timedelta(minutes=15 * 96),
        tz=TZ,
    )
    _, d = _bridge_detail(out)
    assert d["shadow_slope_eur_kwh"] is None
    assert d["shadow_value_delta_eur"] is None
    assert d["shadow_reason"] == "insufficient_history"


def test_runner_passes_option_start_and_timezone() -> None:
    """The call site hands the option, the plan start and the tz on."""
    import inspect

    src = inspect.getsource(ems_runner)
    assert 'getattr(cfg, "terminal_daytype_shadow", False) is True' in src
    assert "tz=view.tz" in src and "first=first" in src
    assert b.LaterOutlook.__dataclass_fields__["shadow_import_prices"].default is None
