"""Year-boundary replay: real ShadowRunner.async_run rounds, 31-12 22:00 to 1-1 02:00.

Consecutive 15-minute rounds on a patched clock, for every catalogue supplier
with a confirmed and an unconfirmed 2027 profile. Synthetic prices and settings
only (negative prices on both sides of midnight, feed-in included).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    TariffOptions,
    tax_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import netting_active_at
from custom_components.alpha_ems_manager.ems.tariffs.status_check import (
    BLOCK_NONE,
    check_next_year,
)
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.price_forecast import (
    PriceForecast,
    PriceInterval,
)
from tests import test_ems_shadow_runner as shadow
from tests.test_ems_runner_tariff_gate import (
    _AUTOMATIC,
    _bundled_timeline,
    _calculator_expected,
)
from tests.year_transition_helpers import catalogue_suppliers

AMS = ZoneInfo("Europe/Amsterdam")
FIRST_ROUND = datetime(2026, 12, 31, 22, 0, tzinfo=AMS)
ROUNDS = 17  # 22:00 .. 02:00 inclusive, every 15 minutes
FIRST_2027_ROUND = 8  # 00:00 on 1 January
STEPS = 192
FIRST_DAY = date(2026, 12, 31)
MIDNIGHT = datetime(2027, 1, 1, tzinfo=AMS).astimezone(UTC)


@pytest.fixture
def no_registry_cache(monkeypatch):
    """No stored registry update: the runner's registry priming sees an empty cache."""
    monkeypatch.setattr(registry_notice, "RegistryCache", shadow._EmptyRegistryCache)


def _market(start_utc: datetime) -> float:
    """Synthetic market price (EUR/kWh excl. VAT), negative around local midnight."""
    local = start_utc.astimezone(AMS)
    minutes = (local.date() - FIRST_DAY).days * 1440 + local.hour * 60 + local.minute
    if 23 * 60 <= minutes < 25 * 60:  # 23:00 .. 01:00
        return -0.04 - 0.001 * (minutes % 7)
    return 0.07 + 0.002 * (minutes // 15 % 9)


def _price_forecasts(days: list[date]) -> dict[date, PriceForecast]:
    out = {}
    for day in days:
        first = datetime(day.year, day.month, day.day, tzinfo=AMS).astimezone(UTC)
        ivs = []
        for i in range(96):
            start = first + timedelta(minutes=15 * i)
            ivs.append(
                PriceInterval(
                    index=i,
                    start_utc=start,
                    end_utc=start + timedelta(minutes=15),
                    source_resolution_minutes=15,
                    source_day=day,
                    market_price_eur_kwh=_market(start),
                    import_price_eur_kwh=0.3,
                    export_price_eur_kwh=0.05,
                )
            )
        out[day] = PriceForecast(
            tz_key="Europe/Amsterdam",
            intervals=tuple(ivs),
            target_day=day,
            expected_intervals=96,
            today_available=True,
        )
    return out


def _round_view(monkeypatch, now: datetime):
    day = now.date()
    monkeypatch.setattr(shadow, "TODAY", day)
    monkeypatch.setattr(shadow, "TOMORROW", day + timedelta(days=1))
    base = shadow._view()
    days = [day + timedelta(days=n) for n in range(4)]
    return replace(base, price_forecasts=_price_forecasts(days))


def _rig(supplier, contract, tl):
    coord = shadow._coordinator()
    coord.config = SimpleNamespace(
        **{
            **shadow.CONFIG_FIELDS,
            **_AUTOMATIC,
            "supplier_id": supplier,
            "contract_id": contract,
        }
    )
    coord.tariff_status_check = None
    return coord


@pytest.mark.parametrize(
    "confirm_2027", [True, False], ids=["confirmed", "unconfirmed"]
)
@pytest.mark.parametrize(("supplier", "contract"), catalogue_suppliers())
def test_rounds_across_the_year_boundary(
    monkeypatch, no_registry_cache, supplier, contract, confirm_2027
):
    tl, registry = _bundled_timeline(supplier, contract, confirm_2027=confirm_2027)
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: tl)
    coord = _rig(supplier, contract, tl)
    runner = coord.ems_shadow

    clock = {"now": FIRST_ROUND}
    monkeypatch.setattr(dt_util, "now", lambda tzinfo=None: clock["now"])
    monkeypatch.setattr(dt_util, "utcnow", lambda: clock["now"].astimezone(UTC))
    monkeypatch.setattr(
        registry_notice,
        "resolve_supplier",
        lambda cfg: tl.resolutions([clock["now"].astimezone(UTC)])[0],
    )
    snaps = []
    real_snapshot = ems_runner.snapshot_from_refresh

    def spy(*args, **kwargs):
        snap = real_snapshot(*args, **kwargs)
        snaps.append(snap)
        return snap

    monkeypatch.setattr(ems_runner, "snapshot_from_refresh", spy)

    regimes = []
    for n in range(ROUNDS):
        now = FIRST_ROUND + timedelta(minutes=15 * n)
        clock["now"] = now
        view = _round_view(monkeypatch, now)
        coord.tariff_status_check = check_next_year(tl, local_today=now.date())
        out = asyncio.run(runner.async_run(coord, now, view))
        assert out is not None, f"round {n} ran no plan"
        snap = snaps[-1]
        assert len(snaps) == n + 1

        # Prices per quarter come from the real calculator, tax of the quarter's year.
        first = now.replace(minute=now.minute // 15 * 15).astimezone(UTC)
        count = len(snap.import_prices)
        assert count >= 96
        expected = _calculator_expected(
            registry, supplier, contract, view, first, count
        )
        starts = [first + timedelta(minutes=15 * i) for i in range(count)]
        local_days = [s.astimezone(AMS).date() for s in starts]
        if confirm_2027:
            assert list(snap.import_prices) == pytest.approx(
                [t.import_price for t in expected]
            )
            exports = list(snap.export_prices)
            for i, d in enumerate(local_days):
                if d.year == 2027:  # 2027 feed-in is never netted
                    assert exports[i] == pytest.approx(expected[i].net_feed_in)
            # Energy tax and VAT are those of each quarter's own year: the
            # tax of the other year would price the same quarter differently.
            for i, d in enumerate(local_days):
                other = date(2027 if d.year == 2026 else 2026, 6, 1)
                (wrong,) = supplier_quarter_tariffs(
                    [_market(starts[i])],
                    [starts[i]],
                    registry,
                    supplier,
                    contract,
                    AMS,
                    energy_tax_excl=tax_at(TariffOptions(), other),
                    vat=0.21,
                )
                assert wrong.import_price != pytest.approx(expected[i].import_price)
        # The window has negative market prices on both sides of midnight.
        markets = [_market(s) for s in starts]
        if first < MIDNIGHT:  # later windows no longer hold a pre-midnight quarter
            assert any(
                m < 0 for m, s in zip(markets, starts, strict=True) if s < MIDNIGHT
            )
        if first < MIDNIGHT + timedelta(hours=1):
            assert any(
                m < 0 for m, s in zip(markets, starts, strict=True) if s >= MIDNIGHT
            )

        # Netting holds for the 2026 quarters only.
        netting = list(snap.netting_quarters)
        assert netting == [d.year == 2026 for d in local_days][: len(netting)]

        # Gate and diagnostics follow the variant.
        gate = snap.tariff_gate
        assert runner.tariff_gate is gate
        block = _tariff_gate_block(coord, now.date())
        regimes.append(block["regime_today"])
        assert block["regime_today"] == (
            "netting_2026" if netting_active_at(now.date()) else "post_netting_2027"
        )
        years = {d.year for d in local_days}
        assert years == ({2026, 2027} if n < FIRST_2027_ROUND else {2027})
        if confirm_2027:
            assert snap.tariffs_confirmed is True
            assert block["blocked_from"] is None
        else:
            assert block["blocked_from"] == "2027-01-01"
            assert gate.first_blocked_date == date(2027, 1, 1)
            assert any(snap.tariff_blocked_steps)
            assert "profile_needs_confirmation" in snap.tariff_reasons
            assert not any(
                b
                for b, d in zip(snap.tariff_blocked_steps, local_days, strict=False)
                if d.year == 2026
            )
        check = coord.tariff_status_check
        assert block["next_year_ready"] is check.next_year_ready
        assert block["next_year_block_reason"] == check.next_year_block_reason
        if now.date() == FIRST_DAY and not confirm_2027:
            assert check.next_year_ready is False
            assert check.next_year_block_reason != BLOCK_NONE

    assert regimes == ["netting_2026"] * FIRST_2027_ROUND + ["post_netting_2027"] * (
        ROUNDS - FIRST_2027_ROUND
    )
    assert len(snaps) == ROUNDS

    # Restart at 00:05 on 1 January: a round runs and the gate is reported.
    selector = ems_runner.LiveSelector()
    runner.non_steerable_source = selector
    now = datetime(2027, 1, 1, 0, 5, tzinfo=AMS)
    clock["now"] = now
    selector.arm_restart(True)
    coord.tariff_status_check = check_next_year(tl, local_today=now.date())
    out = asyncio.run(runner.async_run(coord, now, _round_view(monkeypatch, now)))
    assert out is not None
    assert len(snaps) == ROUNDS + 1
    gate_block = runner.diagnostics()["restart_gate"]
    assert gate_block is not None
    assert gate_block["marker_honoured"] is True
    assert gate_block["restart_source"] == "marker"
    assert isinstance(gate_block["pending"], bool)
    assert isinstance(gate_block["ok_streak"], int)
    assert gate_block["recovery_cycles"] == ems_runner.RECOVERY_CYCLES
    assert snaps[-1].tariffs_confirmed is confirm_2027


# --- half-known price window: only 31-12 published at 22:00 local ----------

KNOWN_QUARTERS = 8  # 22:00 .. 23:45 local


def _history_before(first: datetime, days: int = 8) -> dict[datetime, float]:
    """Synthetic market prices of the days before ``first`` (quarter starts, UTC)."""
    start = first - timedelta(days=days)
    return {
        start + timedelta(minutes=15 * i): _market(start + timedelta(minutes=15 * i))
        for i in range(days * 96)
    }


def _half_known_rig(monkeypatch, now: datetime):
    supplier, contract = catalogue_suppliers()[0].values
    tl, registry = _bundled_timeline(supplier, contract, confirm_2027=True)
    monkeypatch.setattr(registry_notice, "resolve_timeline", lambda cfg, tz: tl)
    coord = _rig(supplier, contract, tl)
    clock = {"now": now}
    monkeypatch.setattr(dt_util, "now", lambda tzinfo=None: clock["now"])
    monkeypatch.setattr(dt_util, "utcnow", lambda: clock["now"].astimezone(UTC))
    monkeypatch.setattr(
        registry_notice,
        "resolve_supplier",
        lambda cfg: tl.resolutions([clock["now"].astimezone(UTC)])[0],
    )
    snaps = []
    real_snapshot = ems_runner.snapshot_from_refresh

    def spy(*args, **kwargs):
        snap = real_snapshot(*args, **kwargs)
        snaps.append(snap)
        return snap

    monkeypatch.setattr(ems_runner, "snapshot_from_refresh", spy)
    return coord, clock, snaps, registry, (supplier, contract)


def _planning_basis(coord, now: datetime):
    return _tariff_gate_block(coord, now.date())["planning_basis"]


def _half_known_round(monkeypatch, coord, clock, now, days, history=None):
    clock["now"] = now
    view = _round_view(monkeypatch, now)
    view = replace(view, price_forecasts=_price_forecasts(days))
    if history is not None:
        view = replace(view, price_history=history)
    else:
        assert not view.price_history  # no history by default
    out = asyncio.run(coord.ems_shadow.async_run(coord, now, view))
    assert out is not None
    return view


def test_half_known_window_without_history_plans_known_quarters_only(
    monkeypatch, no_registry_cache
):
    coord, clock, snaps, _, _ = _half_known_rig(monkeypatch, FIRST_ROUND)
    _half_known_round(monkeypatch, coord, clock, FIRST_ROUND, [FIRST_DAY])
    snap, shadow_runner = snaps[-1], coord.ems_shadow
    now = FIRST_ROUND

    assert len(snap.import_prices) == KNOWN_QUARTERS
    assert not any(snap.price_low_confidence)
    first = FIRST_ROUND.astimezone(UTC)
    starts = [first + timedelta(minutes=15 * i) for i in range(KNOWN_QUARTERS)]
    assert all(s < MIDNIGHT for s in starts)
    fill = shadow_runner.price_fill
    assert fill["filled_quarters"] == 0
    assert fill["prices_estimated"] is False
    assert fill["first_estimated_start"] is None
    assert _planning_basis(coord, now) == "confirmed"


def test_half_known_window_with_history_flags_estimated_quarters(
    monkeypatch, no_registry_cache
):
    coord, clock, snaps, _, _ = _half_known_rig(monkeypatch, FIRST_ROUND)
    first = FIRST_ROUND.astimezone(UTC)
    _half_known_round(
        monkeypatch, coord, clock, FIRST_ROUND, [FIRST_DAY], _history_before(first)
    )
    snap, shadow_runner = snaps[-1], coord.ems_shadow
    now = FIRST_ROUND

    total = len(snap.import_prices)
    assert total > KNOWN_QUARTERS
    low = list(snap.price_low_confidence)
    assert low == [False] * KNOWN_QUARTERS + [True] * (total - KNOWN_QUARTERS)
    fill = shadow_runner.price_fill
    assert fill["prices_estimated"] is True
    assert fill["first_estimated_start"] == MIDNIGHT.isoformat()
    assert fill["total_quarters"] == total
    assert fill["filled_quarters"] == total - KNOWN_QUARTERS
    # 2027 feed-in is never netted, also not on an estimated quarter.
    assert not any(list(snap.netting_quarters)[KNOWN_QUARTERS:])
    assert _planning_basis(coord, now) == "confirmed"


def test_half_known_window_follows_when_the_new_year_prices_arrive(
    monkeypatch, no_registry_cache
):
    coord, clock, snaps, registry, (supplier, contract) = _half_known_rig(
        monkeypatch, FIRST_ROUND
    )
    first = FIRST_ROUND.astimezone(UTC)
    _half_known_round(
        monkeypatch, coord, clock, FIRST_ROUND, [FIRST_DAY], _history_before(first)
    )
    assert coord.ems_shadow.price_fill["prices_estimated"] is True

    now = FIRST_ROUND + timedelta(minutes=15)
    view = _half_known_round(
        monkeypatch,
        coord,
        clock,
        now,
        [FIRST_DAY, date(2027, 1, 1)],
        _history_before(now.astimezone(UTC)),
    )
    snap = snaps[-1]
    assert len(snaps) == 2
    assert _planning_basis(coord, now) == "confirmed"
    count = len(snap.import_prices)
    base = now.astimezone(UTC)
    offset = (MIDNIGHT - base) // timedelta(minutes=15)
    known = 7 + 96  # 22:15 .. 23:45 plus all of 1 January
    expected = _calculator_expected(registry, supplier, contract, view, base, known)
    assert count >= known > offset
    # The supplier part of the window is real, none of it is estimated.
    assert not any(list(snap.price_low_confidence)[:known])
    assert list(snap.import_prices)[offset:known] == pytest.approx(
        [t.import_price for t in expected[offset:known]]
    )
    assert not any(list(snap.netting_quarters)[offset:known])
