"""The ``all_prices_unavailable`` repair issue: hysteresis and wiring."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import build_price_day
from custom_components.alpha_ems_manager.ems_runtime import price_notice
from custom_components.alpha_ems_manager.ems_runtime.price_notice import (
    PriceNotice,
    sync_price_issue,
)

MOD = "custom_components.alpha_ems_manager.ems_runtime.price_notice"
DAY = date(2026, 6, 10)
LATE = datetime(2026, 6, 10, 16, 0, tzinfo=MARKET_TZ)
EARLY = datetime(2026, 6, 10, 10, 0, tzinfo=MARKET_TZ)


def _day(complete: bool = True):
    quarters = market_day_quarters(DAY)
    return build_price_day(
        DAY,
        "nordpool",
        dict.fromkeys(quarters if complete else quarters[:10], 0.1),
        [],
    )


def _coord(*, down=True, stored=None):
    return SimpleNamespace(
        hass=object(),
        price_service=SimpleNamespace(
            last_status=SimpleNamespace(all_sources_down=down)
        ),
        price_store=SimpleNamespace(get_day=lambda d: stored),
        ems_price_notice=PriceNotice(),
    )


def _sync(coord, now):
    with (
        patch(MOD + ".ir") as ir,
        patch.object(
            price_notice.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
    ):
        sync_price_issue(coord, now)
    return ir


def test_raised_only_when_down_uncovered_and_burst_over() -> None:
    n = PriceNotice()
    assert n.update(all_down=True, covered=False, burst_over=False) == (False, False)
    assert n.update(all_down=False, covered=False, burst_over=True) == (False, False)
    assert n.update(all_down=True, covered=True, burst_over=True) == (False, False)
    assert n.update(all_down=True, covered=False, burst_over=True) == (True, False)
    # no re-raise while it stays down
    assert n.update(all_down=True, covered=False, burst_over=True) == (False, False)
    assert n.update(all_down=True, covered=False, burst_over=False) == (False, False)
    assert n.update(all_down=False, covered=True, burst_over=True) == (False, True)
    assert n.update(all_down=False, covered=True, burst_over=True) == (False, False)


def test_sync_creates_after_burst_and_deletes_on_recovery() -> None:
    coord = _coord()
    ir = _sync(coord, LATE.astimezone(UTC))
    assert ir.async_create_issue.call_count == 1
    assert ir.async_create_issue.call_args.args[2] == "all_prices_unavailable"
    assert ir.async_create_issue.call_args.kwargs["translation_key"] == (
        "all_prices_unavailable"
    )
    coord.price_store = SimpleNamespace(get_day=lambda d: _day())
    coord.price_service.last_status = SimpleNamespace(all_sources_down=False)
    ir = _sync(coord, LATE)
    assert ir.async_delete_issue.call_args.args[2] == "all_prices_unavailable"


def test_failed_refresh_during_burst_raises_nothing() -> None:
    assert _sync(_coord(), EARLY).async_create_issue.call_count == 0


def test_single_failed_refresh_with_covering_prices_raises_nothing() -> None:
    ir = _sync(_coord(down=True, stored=_day()), LATE)
    assert ir.async_create_issue.call_count == 0


def test_incomplete_stored_day_does_not_cover() -> None:
    ir = _sync(_coord(down=True, stored=_day(complete=False)), LATE)
    assert ir.async_create_issue.call_count == 1


def test_no_status_is_noop() -> None:
    coord = _coord()
    coord.price_service.last_status = None
    ir = _sync(coord, LATE)
    assert ir.async_create_issue.call_count == 0
    assert ir.async_delete_issue.call_count == 0
