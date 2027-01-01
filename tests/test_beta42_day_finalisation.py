"""A day is sealed once, when it is finalisable, and outlives the evidence.

**The seal exists because the evidence does not outlive the figure.** A day record
is evicted at 365 days; a lifetime investment return has to survive that. So the
day's realised benefit is computed while the record and its prices are both on disk,
persisted beside the day, and folded into a running total when the day is dropped --
which also means eviction needs no prices and no ``await``, and can happen where it
actually happens, inside a synchronous callback.

**This file also corrects the rationale the design was drafted with.** The original
argument was that re-deriving a past day walks its stored state of charge through the
*currently configured* capacity, so a corrected battery capacity would silently
rewrite months of history. Measured against the code, that is false of this figure:
the comparator is four cash legs priced from the meter and reads no capacity, no
efficiency and no state of charge.
:func:`test_the_benefit_is_cash_only_and_no_battery_setting_can_move_it` pins that
rather than leaving it assumed -- it is the boundary property an investment return
actually needs.

What remains, and what these tests hold: the figure is written **once**, it is
written only when the evidence is **complete**, and the version of the comparator
that produced it travels with it -- because beta.42 is itself the release that
corrected the comparator.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    REALIZED_BENEFIT_BASIS_VERSION,
    SEAL_MAX_GAP_QUARTERS,
    SEAL_TERMINAL_REFUSALS,
)
from custom_components.alpha_ems_manager.storage import DayRecord, LearningStore

TZ = "Europe/Amsterdam"


def _complete_day(day: date) -> DayRecord:
    """Return a day with every interval measured, so it can qualify."""
    record = DayRecord(day=day, tz_key=TZ)
    for index in range(record.interval_count):
        record.record_interval(
            index,
            measured_kwh=0.2,
            ev_kwh=None,
            ev_expected=False,
            pv_kwh=0.0,
            grid_import_kwh=0.1,
            grid_export_kwh=0.0,
            soc_percent=50.0,
        )
    return record


# ===========================================================================
# written once
# ===========================================================================


def test_a_day_seals_once_and_a_second_attempt_is_refused() -> None:
    """**Idempotence is the correctness, and it is sharper here than for the
    opening valuation.**

    A second opening valuation moves a reference. A second seal *double-counts* into
    a lifetime total, and no later read could tell that it had.
    """
    record = _complete_day(date(2026, 8, 20))

    assert record.note_final_benefit(
        finalized_at="2026-08-21T00:20:00+00:00",
        benefit_eur=1.25,
        basis_version=REALIZED_BENEFIT_BASIS_VERSION,
    )
    assert not record.note_final_benefit(
        finalized_at="2026-08-21T06:00:00+00:00",
        benefit_eur=99.0,
        basis_version=REALIZED_BENEFIT_BASIS_VERSION,
    )
    assert record.benefit_eur_final == 1.25
    assert record.benefit_finalized_at == "2026-08-21T00:20:00+00:00"
    assert record.benefit_basis_version == REALIZED_BENEFIT_BASIS_VERSION


def test_the_seal_survives_a_round_trip_and_carries_its_basis() -> None:
    """All three fields or none, because a lifetime sum of unattributable addends
    is not evidence.

    beta.42 is the release that *corrected* the comparator, so a figure produced by
    the old one has to remain identifiable rather than be quietly added to figures
    produced by the new one.
    """
    day = date(2026, 8, 20)
    record = _complete_day(day)
    record.note_final_benefit(
        finalized_at="2026-08-21T00:20:00+00:00",
        benefit_eur=-0.4,
        basis_version="b41_household_position",
    )

    restored = DayRecord.from_dict(day, record.to_dict(), TZ)

    assert restored is not None
    assert restored.benefit_eur_final == -0.4
    assert restored.benefit_basis_version == "b41_household_position"


def test_a_malformed_seal_reads_as_unsealed_and_never_as_zero() -> None:
    """The two say opposite things.

    A day that reads as sealed-at-nothing is indistinguishable from a day the
    battery genuinely saved nothing, and the first would silently anchor a lifetime
    total. So a partial or non-numeric entry degrades to *unsealed*, which is a
    state that reports itself.
    """
    day = date(2026, 8, 20)
    payload = _complete_day(day).to_dict()

    for broken in (
        {"v": 1.0},  # no instant, no basis
        {"at": "2026-08-21T00:20:00+00:00", "v": 1.0},  # no basis
        {"at": "2026-08-21T00:20:00+00:00", "bv": "b42", "v": "1.0"},  # not numeric
        {"at": "2026-08-21T00:20:00+00:00", "bv": "b42", "v": float("nan")},
        {"at": "", "bv": "b42", "v": 1.0},
    ):
        restored = DayRecord.from_dict(day, {**payload, "bf": broken}, TZ)
        assert restored is not None
        assert restored.final_benefit is None, broken
        assert restored.benefit_eur_final is None, broken


def test_a_sealed_zero_is_kept_because_it_is_a_real_measurement() -> None:
    """A day the battery did not help is evidence, not a missing value."""
    day = date(2026, 8, 20)
    record = _complete_day(day)
    record.note_final_benefit(
        finalized_at="2026-08-21T00:20:00+00:00",
        benefit_eur=0.0,
        basis_version=REALIZED_BENEFIT_BASIS_VERSION,
    )

    restored = DayRecord.from_dict(day, record.to_dict(), TZ)

    assert restored is not None
    assert restored.benefit_eur_final == 0.0
    assert restored.final_benefit is not None


def test_a_document_without_the_key_is_byte_identical_to_a_beta41_one() -> None:
    """Additive, like every storage bump before it.

    An installation that has sealed nothing writes the document beta.41 wrote.
    """
    payload = _complete_day(date(2026, 8, 20)).to_dict()

    assert "bf" not in payload


# ===========================================================================
# the lifetime cursor
# ===========================================================================


def test_the_cursor_refuses_a_day_it_has_already_counted(hass) -> None:
    """**Monotonic by refusal, not by convention.**

    This is what makes a replay after a lost write harmless: the store is rewritten
    from memory on every closed quarter, so the same seal can reach disk twice, and
    a cursor that merely *tended* forwards would add the day twice with it.
    """
    store = LearningStore(hass, "entry")

    assert store.seal_day(date(2026, 8, 20), 1.0)
    assert not store.seal_day(date(2026, 8, 20), 1.0)
    assert not store.seal_day(date(2026, 8, 19), 5.0)

    assert store.sealed_benefit_eur == 1.0
    assert store.sealed_through == date(2026, 8, 20)


def test_a_backwards_clock_cannot_rewind_the_lifetime_total(hass) -> None:
    """A Pi without a real-time clock hands Home Assistant a date years ahead until
    NTP corrects it, and the correction is a jump *backwards*.

    ``prune`` already clamps its reference for this reason. The cursor needs the
    same protection against a different consequence: re-adding days it has counted.
    """
    store = LearningStore(hass, "entry")
    store.seal_day(date(2030, 1, 1), 3.0)

    assert not store.seal_day(date(2026, 8, 20), 2.0)
    assert store.sealed_benefit_eur == 3.0


def test_eviction_folds_a_sealed_day_and_skips_an_unsealed_one(hass) -> None:
    """**The value was computed when the day was finalisable, so eviction needs no
    prices** -- which is what makes this possible in a synchronous callback at all.

    An unsealed day contributes nothing and does not advance the cursor, so the gap
    it leaves in the lifetime coverage stays visible instead of being stepped over.
    """
    store = LearningStore(hass, "entry")
    old = date(2026, 1, 1)
    older = old - timedelta(days=1)
    for day, benefit in ((older, None), (old, 2.5)):
        record = _complete_day(day)
        if benefit is not None:
            record.note_final_benefit(
                finalized_at=f"{day.isoformat()}T00:20:00+00:00",
                benefit_eur=benefit,
                basis_version=REALIZED_BENEFIT_BASIS_VERSION,
            )
        store.days[day] = record
    store.days[date(2027, 6, 1)] = _complete_day(date(2027, 6, 1))

    removed = store.prune(date(2027, 6, 1))

    assert removed == 2
    assert store.sealed_benefit_eur == 2.5
    assert store.sealed_through == old
    # **The count is what makes the gap visible.** Folding the unsealed day at zero
    # would leave the total and the cursor exactly where they are -- the mutation
    # table found that, and it means an average computed from this figure would be
    # divided by a day nobody measured.
    assert store.sealed_day_count == 1


def test_the_lifetime_total_round_trips_with_its_cursor(hass) -> None:
    """Together or not at all.

    A cursor without its total, or a total without its cursor, would let the next
    seal add to a figure whose coverage nothing can state. Half a lifetime total is
    not a smaller one.
    """
    store = LearningStore(hass, "entry")
    store.seal_day(date(2026, 8, 20), 4.25)

    payload = store.to_dict()

    assert payload["sealed"] == {"through": "2026-08-20", "eur": 4.25, "days": 1}


# ===========================================================================
# the predicate, and the property the whole design exists for
# ===========================================================================


@pytest.fixture
async def sealable(
    hass, supplier_price_path, setup_integration, source_entities, frank, freezer
):
    """Return a coordinator holding one complete, priceable yesterday.

    Yesterday's prices sit only in the forecast history, which is the state every
    day older than tomorrow is really in.
    """

    from custom_components.alpha_ems_manager.price_forecast import build_price_snapshot

    from .forecast_helpers import NORMAL, local
    from .test_beta33_campaign_wiring import planning_coordinator

    # The plan is solved for the fixed NORMAL day, but the seal pass, the stamps
    # and any refresh read dt_util.utcnow(): pin it inside that day so nothing in
    # the fixture or the tests depends on the real clock or a real boundary.
    # The set-up refresh ran without sources and queued a skip retry on the wall
    # clock. Jumping the clock forward past it would fire it inside the fixture,
    # and that refresh would seal the day before the test is ready for it.
    setup_integration.runtime_data.ems_shadow.cancel_retry()
    freezer.move_to(local(NORMAL, 10, 20))

    coordinator = await planning_coordinator(hass, setup_integration, frank)
    plan = (coordinator.data or {}).get("battery_plan")
    assert plan is not None

    today = plan.target_day
    yesterday = today - timedelta(days=1)

    record = DayRecord(day=yesterday, tz_key=TZ)
    for index in range(record.interval_count):
        record.record_interval(
            index,
            measured_kwh=0.25,
            ev_kwh=None,
            ev_expected=False,
            pv_kwh=0.4 if 30 <= index < 60 else 0.0,
            grid_import_kwh=0.1 if index < 30 else 0.0,
            grid_export_kwh=0.05 if 30 <= index < 60 else 0.0,
            soc_percent=20.0 + (index % 40),
        )
    coordinator.store.days[yesterday] = record

    live = (coordinator.price_forecasts or {}).get(today)
    assert live is not None
    snapshot = build_price_snapshot(
        replace(live, target_day=yesterday),
        issued_at=datetime(
            yesterday.year, yesterday.month, yesterday.day, 14, 0, tzinfo=UTC
        ),
        interval_count=record.interval_count,
    )
    coordinator.history.add_price_snapshot(snapshot)
    coordinator.price_forecasts.pop(yesterday, None)

    return coordinator, plan, yesterday, today


def test_a_complete_priced_past_day_is_finalizable(sealable) -> None:
    """The positive case, so the negatives below are not passing vacuously."""
    coordinator, _plan, yesterday, today = sealable

    assert coordinator.day_finalizable(yesterday, today) == (True, "finalizable")


def test_today_is_never_finalizable(sealable) -> None:
    """**Midnight is not the same thing as final**, and this is the near side of it.

    A day still gaining intervals cannot be sealed at what it has so far.
    """
    coordinator, _plan, _yesterday, today = sealable

    assert coordinator.day_finalizable(today, today) == (False, "day_not_past")


def test_gaps_over_the_limit_withhold_the_seal(sealable) -> None:
    """A day short more than ``SEAL_MAX_GAP_QUARTERS`` quarters is never sealed.

    A quarter spanning midnight closes *after* it and is filed against the day
    it started in; sealing on the clock would seal the day short, permanently.
    """
    coordinator, _plan, yesterday, today = sealable
    record = coordinator.store.days[yesterday]
    for index in range(SEAL_MAX_GAP_QUARTERS + 1):
        record.measured[index] = None

    assert coordinator.day_finalizable(yesterday, today) == (False, "intervals_missing")
    assert "intervals_missing" in SEAL_TERMINAL_REFUSALS


def _gap_day(sealable, gaps: tuple[int, ...] = (10, 11, 50)):
    """Make yesterday a day with ``gaps`` incomplete quarters that still carry
    real grid, load and battery figures in the other series (non-vacuous)."""
    coordinator, plan, yesterday, today = sealable
    record = coordinator.store.days[yesterday]
    for index in gaps:
        record.measured[index] = None
    return coordinator, plan, yesterday, today, record


def test_a_day_with_a_few_gaps_is_finalizable(sealable) -> None:
    coordinator, _plan, yesterday, today, record = _gap_day(sealable)
    assert coordinator._day_gap_indexes(record) == (10, 11, 50)
    assert coordinator.day_finalizable(yesterday, today) == (True, "finalizable")


def test_the_gap_limit_is_inclusive(sealable) -> None:
    gaps = tuple(range(SEAL_MAX_GAP_QUARTERS))
    coordinator, _plan, yesterday, today, _record = _gap_day(sealable, gaps)
    assert coordinator.day_finalizable(yesterday, today) == (True, "finalizable")


def test_a_gap_day_still_refuses_a_missing_figure_at_a_non_gap_quarter(
    sealable,
) -> None:
    """Only the three predicates skip the gap quarters, and only at those."""
    coordinator, _plan, yesterday, today, record = _gap_day(sealable)
    # load: a measured quarter whose EV sample is missing keeps its known total,
    # so it no longer refuses the seal
    record.ev_expected = [False] * record.interval_count
    record.ev_expected[20] = True
    assert coordinator.day_finalizable(yesterday, today) == (True, "finalizable")
    record.ev_expected[20] = False
    # grid flow
    record.grid_import[30] = None
    assert coordinator.day_finalizable(yesterday, today) == (
        False,
        "grid_flows_incomplete",
    )
    record.grid_import[30] = 0.0
    # production
    coordinator.config = replace(
        coordinator.config, has_pv=True, pv_power_entity="sensor.synthetic_pv"
    )
    record.pv[31] = None
    assert coordinator.day_finalizable(yesterday, today) == (
        False,
        "production_incomplete",
    )


def test_gap_quarters_skip_the_three_predicates_and_nothing_else(sealable) -> None:
    """A gap quarter missing load flow, grid and PV figures does not refuse."""
    coordinator, _plan, yesterday, today, record = _gap_day(sealable)
    coordinator.config = replace(
        coordinator.config, has_pv=True, pv_power_entity="sensor.synthetic_pv"
    )
    record.ev_expected = [False] * record.interval_count
    record.ev_expected[10] = True
    record.pv[10] = None
    record.grid_import[11] = None
    record.grid_export[50] = None
    assert coordinator.day_finalizable(yesterday, today) == (True, "finalizable")


def test_a_gap_quarter_without_a_price_still_refuses(sealable) -> None:
    coordinator, _plan, yesterday, today, record = _gap_day(sealable)
    buy, sell, basis = coordinator._prices_for_day(yesterday, record.interval_count)
    buy = list(buy)
    buy[10] = None
    coordinator._prices_for_day = lambda *_a, **_k: (buy, sell, basis)
    assert coordinator.day_finalizable(yesterday, today) == (False, "price_hole")


def test_a_gap_day_with_unstored_prices_keeps_the_price_refusal(sealable) -> None:
    coordinator, _plan, yesterday, today, _record = _gap_day(sealable)
    coordinator._prices_for_day = lambda *_a, **_k: None
    usable, reason = coordinator.day_finalizable(yesterday, today)
    assert usable is False
    assert reason != "intervals_missing"


def test_the_candidate_scan_lists_a_gap_day_and_omits_a_day_over_the_limit(
    sealable,
) -> None:
    """Both days are priced-from-index candidates only when the data predicate
    passes; the partition is made not resident so the scan reaches the end."""
    coordinator, _plan, yesterday, today, _record = _gap_day(sealable)
    coordinator.history.partition_loaded = lambda _day: False
    row = coordinator.history.row(yesterday)
    assert row is not None and row.price_fingerprints
    assert coordinator._seal_candidates(today, 10) == [yesterday]

    over = coordinator.store.days[yesterday]
    for index in range(SEAL_MAX_GAP_QUARTERS + 1):
        over.measured[index] = None
    assert coordinator._seal_candidates(today, 10) == []


async def test_the_sealed_gap_day_excludes_the_gap_quarters(sealable) -> None:
    """The sealed benefit equals the benefit with the gap quarters masked in every
    series, differs from the day with them present, and carries ``gq``."""
    coordinator, plan, yesterday, today, record = _gap_day(sealable)
    limits = plan.state.limits
    gaps = (10, 11, 50)
    buy, sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    # the gap quarters carry real figures in the other series
    for index in gaps:
        assert record.grid_import_at(index) is not None
        assert record.soc_at(index) is not None
    series = coordinator._realized_series(record, (buy, sell), limits)
    present = coordinator._realized_window_for(series, limits)
    masked = {k: list(v) for k, v in series.items()}
    for key in (
        "grid_import_kwh",
        "grid_export_kwh",
        "load_kwh",
        "production_kwh",
        "battery_charge_kwh",
        "battery_discharge_kwh",
    ):
        for index in gaps:
            masked[key][index] = None
    expected = coordinator._realized_window_for(masked, limits)
    assert expected.realized_battery_benefit_eur != pytest.approx(
        present.realized_battery_benefit_eur
    )

    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    sealed = coordinator.store.days[yesterday]
    assert sealed.benefit_eur_final == pytest.approx(
        round(expected.realized_battery_benefit_eur, 6)
    )
    assert sealed.final_benefit["gq"] == 3
    assert sealed.benefit_gap_quarters == 3
    report = coordinator._seal_pass_report()
    assert report["gap_days_sealed_last_pass"] == [
        {"d": yesterday.isoformat(), "excluded_quarters": 3, "coverage_percent": 96.9}
    ]
    # a second pass seals nothing and the report is empty again
    assert await coordinator.async_seal_finalizable_days(plan, today) == 0
    assert coordinator._seal_pass_report()["gap_days_sealed_last_pass"] == []


async def test_a_gap_day_finance_row_has_no_cost_without_battery(sealable) -> None:
    coordinator, plan, yesterday, today, _record = _gap_day(sealable)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(yesterday.isoformat())
    assert row["cost_without_battery_eur"] is None
    assert row["reasons"]["cost_without_battery_eur"]


async def test_a_complete_day_has_no_gap_marker(sealable) -> None:
    coordinator, plan, yesterday, today = sealable
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    sealed = coordinator.store.days[yesterday]
    assert "gq" not in sealed.final_benefit
    assert sealed.benefit_gap_quarters == 0
    assert coordinator._seal_pass_report()["gap_days_sealed_last_pass"] == []


def test_the_gap_report_is_bounded_at_seven(sealable) -> None:
    coordinator, *_ = sealable
    coordinator._last_seal_gap_days = [
        {"d": f"2026-01-{n:02d}", "excluded_quarters": 1, "coverage_percent": 99.0}
        for n in range(1, 12)
    ]
    assert len(coordinator._seal_pass_report()["gap_days_sealed_last_pass"]) == 7


def test_the_gap_marker_round_trips_and_malformed_ones_are_ignored() -> None:
    from custom_components.alpha_ems_manager.const import STORAGE_VERSION

    record = _complete_day(date(2026, 8, 20))
    record.note_final_benefit(
        finalized_at="t",
        benefit_eur=1.0,
        basis_version=REALIZED_BENEFIT_BASIS_VERSION,
        gap_quarters=4,
    )
    restored = DayRecord.from_dict(record.day, record.to_dict(), TZ)
    assert restored is not None
    assert restored.final_benefit["gq"] == 4
    assert restored.benefit_gap_quarters == 4
    assert STORAGE_VERSION == 2
    assert REALIZED_BENEFIT_BASIS_VERSION == "b42_no_battery_net_cash"
    for bad in (-1, 0, "3", True, 2.5, None):
        payload = record.to_dict()
        payload["bf"]["gq"] = bad
        again = DayRecord.from_dict(record.day, payload, TZ)
        assert again is not None
        assert again.benefit_eur_final == 1.0
        assert "gq" not in again.final_benefit
        assert again.benefit_gap_quarters == 0
    zero = _complete_day(date(2026, 8, 21))
    zero.note_final_benefit(
        finalized_at="t",
        benefit_eur=1.0,
        basis_version=REALIZED_BENEFIT_BASIS_VERSION,
        gap_quarters=True,
    )
    assert "gq" not in zero.final_benefit


def test_an_expected_but_unrecorded_flexible_load_still_seals(sealable) -> None:
    """The house meter includes the EV, so the whole-house figure is known.

    Only the base/EV split is unknown for that quarter, so the day can seal.
    """
    coordinator, _plan, yesterday, today = sealable
    record = coordinator.store.days[yesterday]
    record.ev_expected[10] = True
    record.ev[10] = None

    assert record.total_load_at(10) is not None
    assert coordinator.day_finalizable(yesterday, today) == (True, "finalizable")


def test_a_day_with_no_stored_prices_is_not_sealed_at_a_smaller_number(
    sealable,
) -> None:
    """**The clause that matters most for a cumulative figure.**

    An unpriced past interval shrinks the day's total in silence, always in the same
    direction, so a lifetime sum of quietly-short days is biased rather than noisy.
    A day with a price hole is not sealed at a smaller number -- it is not sealed.
    """
    coordinator, _plan, yesterday, today = sealable
    unpriced = yesterday - timedelta(days=1)
    coordinator.store.days[unpriced] = _complete_day(unpriced)

    # **The token narrowed in beta.50 and the day did not.** ``no_stored_prices``
    # used to cover both a month that never had an issuance and one whose partition
    # simply was not in memory, and only the first is a fact about the day. This day
    # has no index row at all, so it is the terminal case.
    assert coordinator.day_finalizable(unpriced, today) == (
        False,
        "prices_never_stored",
    )


async def test_sealing_is_idempotent_across_repeated_refreshes(sealable) -> None:
    """The refresh runs every fifteen minutes and offers every retained past day.

    The second pass must seal nothing, or the lifetime total grows by one day's
    benefit every quarter of an hour.
    """
    coordinator, plan, _yesterday, today = sealable

    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    assert await coordinator.async_seal_finalizable_days(plan, today) == 0
    assert await coordinator.async_seal_finalizable_days(plan, today) == 0


async def test_the_benefit_is_cash_only_and_no_battery_setting_can_move_it(
    sealable,
) -> None:
    """**The boundary test on the investment-return numerator**, and it corrects a
    claim this file was first written to make.

    The rationale drafted for the seal was that re-deriving a past day walks its
    stored state of charge through the *currently configured* capacity, so a
    corrected capacity would rewrite months of history. Measured, that is false of
    *this* figure: the comparator is four cash legs -- import and export, actual and
    counterfactual -- priced from the meter, and it reads no state of charge, no
    capacity and no efficiency. Doubling the capacity moves it by nothing.

    That is worth pinning rather than quietly relying on, because it is exactly the
    property an investment return needs: a numerator no planner term, no forecast
    and no hardware setting can reach. What the seal is actually for is eviction --
    the day record goes at 365 days and the lifetime total has to outlive it.
    """
    from dataclasses import replace as dc_replace

    coordinator, plan, yesterday, today = sealable
    limits = plan.state.limits
    record = coordinator.store.days[yesterday]

    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    sealed = record.benefit_eur_final
    assert sealed is not None

    for factor, efficiency in ((2.0, 0.7), (0.5, 0.99)):
        moved = dc_replace(
            limits,
            capacity_kwh=limits.capacity_kwh * factor,
            discharge_efficiency=efficiency,
        )
        assert coordinator._day_benefit_eur(record, yesterday, moved) == pytest.approx(
            sealed
        ), (factor, efficiency)

    assert record.benefit_eur_final == sealed
    assert await coordinator.async_seal_finalizable_days(plan, today) == 0


async def test_the_lifetime_total_reports_the_days_it_does_not_cover(sealable) -> None:
    """A total missing one of its terms is a different number wearing the same name.

    So a retained past day carrying no sealed figure is counted and published rather
    than hidden: the figure is a true measurement of the days it covers, and a reader
    is told which days those are.

    Measured as a *delta*, because the fixture's own history already contains past
    days this coordinator cannot seal -- which is the realistic case, and pinning an
    absolute count here would pin the fixture rather than the behaviour.
    """
    coordinator, plan, yesterday, today = sealable

    await coordinator.async_seal_finalizable_days(plan, today)
    before = coordinator.lifetime_benefit(today)

    gap = yesterday - timedelta(days=30)
    assert gap not in coordinator.store.days, "the added day must be a new one"
    coordinator.store.days[gap] = _complete_day(gap)
    await coordinator.async_seal_finalizable_days(plan, today)
    after = coordinator.lifetime_benefit(today)

    # The added day has no prices, so it cannot be sealed -- and it is reported as a
    # day the total does not cover rather than passed over in silence.
    assert after["sealed_days"] == before["sealed_days"] == 1
    assert after["unsealed_past_days"] == before["unsealed_past_days"] + 1
    assert after["sealed_through"] == yesterday.isoformat()
    assert after["basis_version"] == REALIZED_BENEFIT_BASIS_VERSION


# ===========================================================================
# the comparator itself, computed a second way
# ===========================================================================
#
# **The capacity test above is not enough, and the mutation table is what proved
# it.** ``F7`` swaps ``realized_battery_benefit_eur`` for
# ``realized_net_value_eur`` and ``B1`` feeds the counterfactual the EV-excluded
# baseline again -- the two defects this release exists to correct -- and *both
# survived*. Neither figure reads a capacity, so a test that only varies the
# hardware settings cannot tell them apart.
#
# So the arithmetic is checked against an independent walk of the same record: the
# same four cash legs, summed here from the stored series and the stored prices,
# with the whole-house load. A wrong formula and a wrong load boundary both move
# the number, and both now fail.


def _expected_benefit(coordinator, record, day) -> float:
    """Return the day's benefit computed independently of the coordinator.

    ``N = max(0, L - PV)`` is what the meter would have imported with no battery
    and ``X = max(0, PV - L)`` what it would have exported anyway, both against the
    **whole household** load -- the boundary ``grid_import_at`` is measured on.
    """
    buy, sell, _basis = coordinator._prices_for_day(day, record.interval_count)
    counterfactual = actual = 0.0
    for index in range(record.interval_count):
        price_in, price_out = buy[index], sell[index]
        load = record.total_load_at(index)
        pv = record.pv_at(index) or 0.0
        imported = record.grid_import_at(index)
        exported = record.grid_export_at(index)
        if None in (price_in, price_out, load, imported, exported):
            continue
        counterfactual += price_in * max(0.0, load - pv) - price_out * max(
            0.0, pv - load
        )
        actual += price_in * imported - price_out * exported
    return round(counterfactual - actual, 4)


def test_the_sealed_benefit_is_the_cash_comparator_and_not_the_household_position(
    sealable,
) -> None:
    """**The correction, checked against arithmetic done a second way.**

    ``realized_net_value_eur`` equals ``TRUE - sum(p*min(I,N)) + sum(s*X)``: it
    subtracts an import bill no battery could have avoided and credits PV export
    that needed none, so it is structurally negative for any household that imports
    anything and would have reported that the battery destroys value.

    Both figures are asserted -- the right one matched, the wrong one *not* matched
    -- because an equality alone would pass on a day where the two happened to
    coincide.
    """
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    limits = plan.state.limits

    benefit = coordinator._day_benefit_eur(record, yesterday, limits)
    expected = _expected_benefit(coordinator, record, yesterday)

    assert benefit == pytest.approx(expected, abs=1e-3), (benefit, expected)

    buy, sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    window = coordinator._realized_window_for(
        coordinator._realized_series(record, (buy, sell), limits), limits
    )
    assert window.realized_net_value_eur != pytest.approx(benefit, abs=1e-3), (
        "the household position and the battery comparator must be distinguishable "
        "on this fixture, or this test proves nothing"
    )


def test_the_counterfactual_is_differenced_against_the_meter_it_is_compared_to(
    sealable,
) -> None:
    """**Phase 7's cross-phase defect, pinned.**

    Phase 1 and Phase 2 establish the EV-excluded baseline at every hop, and for a
    stated reason: the optimiser must not reserve energy to cover a charging session
    it may itself schedule. Phase 7 then differenced that baseline against
    ``grid_import_at``, which *includes* the vehicle. Only one of the two terms had
    been re-based, so on any interval the EV drew, ``max(0, load - pv) - import``
    collapsed to zero and the battery's whole contribution vanished from the
    realised figures with nothing saying so.

    The witness is the vehicle itself: with a draw recorded, the two boundaries give
    different answers, and the published figure has to be the one measured on the
    same meter as the import it is compared against.
    """
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    for index in range(8, 20):
        record.ev_expected[index] = True
        record.ev[index] = 0.15

    baseline = [record.baseline_at(i) for i in range(record.interval_count)]
    whole = [record.total_load_at(i) for i in range(record.interval_count)]
    assert baseline != whole, "the fixture must record a draw, or nothing is proved"

    benefit = coordinator._day_benefit_eur(record, yesterday, plan.state.limits)

    assert benefit == pytest.approx(
        _expected_benefit(coordinator, record, yesterday), abs=1e-3
    )


async def test_a_sealed_day_is_never_priced_again(sealable) -> None:
    """The pass runs every fifteen minutes over every retained past day.

    Re-pricing a sealed one cannot change its figure -- the write-once guard sees to
    that -- but it walks a year of days through the whole realised window each time,
    for an answer already on disk. The skip is what keeps a refresh cheap, so it is
    asserted rather than assumed.
    """
    coordinator, plan, yesterday, today = sealable
    priced: list = []
    original = coordinator._day_benefit_eur

    def _counting(record, day, limits):
        priced.append(day)
        return original(record, day, limits)

    coordinator._day_benefit_eur = _counting
    try:
        assert await coordinator.async_seal_finalizable_days(plan, today) == 1
        assert priced == [yesterday]
        priced.clear()
        assert await coordinator.async_seal_finalizable_days(plan, today) == 0
        assert priced == []
    finally:
        coordinator._day_benefit_eur = original


# ===========================================================================
# the accounting prices like the LP when tariff options are set
# ===========================================================================

_RULES_FROM = "2020-01-01"
_IMPORT_FROM_MARKET = (0.05 + 0.015 + 0.088) * 1.21
_EXPORT_FROM_MARKET = 0.05 + 0.0182


def _with_options(coordinator):
    from dataclasses import replace as dc_replace

    coordinator.config = dc_replace(
        coordinator.config, tariff_rules_from=_RULES_FROM, energy_tax_eur_kwh=0.088
    )


def _with_market(forecast, market=0.05):
    from dataclasses import replace as dc_replace

    return dc_replace(
        forecast,
        intervals=tuple(
            dc_replace(iv, market_price_eur_kwh=market) for iv in forecast.intervals
        ),
    )


def _economic_args(coordinator, today, tz):
    from custom_components.alpha_ems_manager.simulation import IntervalDemand

    forecast = coordinator.price_forecasts[today]
    count = len(forecast.intervals)
    return {
        "demands": tuple(
            IntervalDemand(index=i, baseline_kwh=0.1) for i in range(count)
        ),
        "today": today,
        "tomorrow": today + timedelta(days=1),
        "tz": tz,
        "today_interval_count": count,
        "price_forecasts": coordinator.price_forecasts,
    }


def test_prices_for_day_live_forecast_uses_tariff_options(sealable) -> None:
    coordinator, _plan, _yesterday, today = sealable
    coordinator.price_forecasts[today] = _with_market(
        coordinator.price_forecasts[today]
    )
    plain = coordinator._prices_for_day(today, 96)
    assert plain is not None
    _with_options(coordinator)
    buy, sell, basis = coordinator._prices_for_day(today, 96)
    assert basis == "live_forecast"
    priced = [b for b in buy if b is not None]
    assert priced
    assert all(b == pytest.approx(_IMPORT_FROM_MARKET) for b in priced)
    assert all(s == pytest.approx(_EXPORT_FROM_MARKET) for s in sell if s is not None)
    assert buy != plain[0]


def test_stored_snapshot_day_is_never_repriced(sealable) -> None:
    from custom_components.alpha_ems_manager.const import PRICE_BASIS_STORED_SNAPSHOT

    coordinator, _plan, yesterday, _today = sealable
    count = coordinator.store.days[yesterday].interval_count
    before = coordinator._prices_for_day(yesterday, count)
    assert before is not None and before[2] == PRICE_BASIS_STORED_SNAPSHOT
    _with_options(coordinator)
    after = coordinator._prices_for_day(yesterday, count)
    assert after == before


def test_realized_window_uses_tariff_prices(sealable) -> None:
    coordinator, plan, yesterday, today = sealable
    record = coordinator.store.days[yesterday]
    limits = plan.state.limits
    live = _with_market(coordinator.price_forecasts[today])
    from dataclasses import replace as dc_replace

    coordinator.price_forecasts[yesterday] = dc_replace(live, target_day=yesterday)
    plain = coordinator._prices_for_day(yesterday, record.interval_count)
    _with_options(coordinator)
    buy, sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    assert buy != plain[0]
    window = coordinator._realized_window_for(
        coordinator._realized_series(record, (buy, sell), limits), limits
    )
    old = coordinator._realized_window_for(
        coordinator._realized_series(record, (plain[0], plain[1]), limits), limits
    )
    assert window.realized_no_battery_cost_eur != old.realized_no_battery_cost_eur


async def test_sealing_a_day_seals_its_finance_row_once(sealable) -> None:
    """The finance hook runs inside the real seal pass and never replaces a row."""
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    # The LP ledger stores wear as a negative return component.
    sealed_lp = SealedDay(iso, 0.0, 0.0, -0.4, 0.0, -0.4, 96, 0.0, True, None, 10.0, 0)
    coordinator.ems_shadow.net_return._sealed_days = [sealed_lp]
    store = coordinator.finance_day_store
    assert store.get_row(iso) is None

    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = store.get_row(iso)
    assert row is not None
    assert row["wear_eur"] == pytest.approx(0.4)  # positive cost
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"]

    assert await coordinator.async_seal_finalizable_days(plan, today) == 0
    assert store.get_row(iso) == row
    assert store.ignored == 0


def _hand_loss_kwh(coordinator, record, limits, i) -> float:
    """Modelled inverter loss of quarter ``i`` (quarter 0 has no SoC step)."""
    if i == 0:
        return 0.0
    eta = coordinator.inverter_profile.eta_i
    delta = (record.soc_at(i) - record.soc_at(i - 1)) / 100.0 * limits.capacity_kwh
    return max(0.0, delta) * (1 / eta - 1) + max(0.0, -delta) * (1 - eta)


def _load_basis_offset(*args):
    from custom_components.alpha_ems_manager.coordinator import (
        _load_basis_offset as offset,
    )

    return offset(*args)


def _expected_no_battery_cost(coordinator, record, day, limits=None) -> float:
    # Hand calculation per quarter on the AC load (house load less the modelled
    # conversion loss): max(load - pv, 0) * buy - max(pv - load, 0) * sell
    buy, sell, _basis = coordinator._prices_for_day(day, record.interval_count)
    total = 0.0
    for i in range(record.interval_count):
        load = max(
            0.0,
            record.total_load_at(i) - _hand_loss_kwh(coordinator, record, limits, i),
        )
        pv = record.pv_at(i) or 0.0
        total += buy[i] * max(0.0, load - pv) - sell[i] * max(0.0, pv - load)
    return total


async def test_finance_row_cost_without_battery_is_the_measured_counterfactual(
    sealable,
) -> None:
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    record = coordinator.store.days[yesterday]
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 0.0, 0.0, -0.4, 0.0, -0.4, 96, 0.0, True, None, 10.0, 0)
    ]
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(iso)
    expected = _expected_no_battery_cost(
        coordinator, record, yesterday, plan.state.limits
    )
    assert row["cost_without_battery_eur"] == pytest.approx(expected, abs=1e-3)
    assert "cost_without_battery_eur" not in row["reasons"]
    # The lifetime benefit stays on the house-load window; the row baseline is
    # on the AC load, so it sits below the house-load baseline.
    buy, sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    window = coordinator._realized_window_for(
        coordinator._realized_series(record, (buy, sell), plan.state.limits),
        plan.state.limits,
    )
    benefit = coordinator._day_benefit_eur(record, yesterday, plan.state.limits)
    assert (
        window.realized_no_battery_net_cash_eur - window.realized_net_cash_flow_eur
        == (pytest.approx(benefit, abs=1e-3))
    )
    assert row["cost_without_battery_eur"] < window.realized_no_battery_net_cash_eur


def test_no_battery_cost_none_without_prices(sealable) -> None:
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    coordinator._prices_for_day = lambda *_a, **_k: None
    assert coordinator._no_battery_cost(record, yesterday, plan.state.limits) == (
        None,
        "no_prices",
    )


def test_no_battery_cost_none_when_a_quarter_misses_load_or_pv(sealable) -> None:
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    record.pv[10] = None
    value, reason = coordinator._no_battery_cost(record, yesterday, plan.state.limits)
    assert value is None
    assert reason


def test_no_battery_cost_is_built_on_the_ac_load(sealable) -> None:
    """AC-1/AC-5: the baseline subtracts the modelled loss; the loss is exposed."""
    coordinator, plan, yesterday, _today = sealable
    limits = plan.state.limits
    record = coordinator.store.days[yesterday]
    value, reason = coordinator._no_battery_cost(record, yesterday, limits)
    assert reason == ""
    assert value == pytest.approx(
        _expected_no_battery_cost(coordinator, record, yesterday, limits), abs=1e-3
    )
    buy, _sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    house = coordinator._day_realized_window(record, yesterday, limits)
    assert house.realized_no_battery_net_cash_eur != pytest.approx(value)
    kwh, eur = coordinator._conversion_loss(record, yesterday, limits)
    losses = [
        _hand_loss_kwh(coordinator, record, limits, i)
        for i in range(record.interval_count)
    ]
    assert kwh > 0
    assert kwh == pytest.approx(sum(losses))
    assert eur == pytest.approx(sum(x * buy[i] for i, x in enumerate(losses)))
    # Lifetime benefit input stays on house load.
    assert coordinator._day_benefit_eur(record, yesterday, limits) == pytest.approx(
        house.realized_battery_benefit_eur
    )


def test_no_battery_cost_incomplete_without_inverter_profile(sealable) -> None:
    """AC-2: no profile is incomplete, never a house-load value."""
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    coordinator.inverter_profile = None
    assert coordinator._no_battery_cost(record, yesterday, plan.state.limits) == (
        None,
        "incomplete_quarters",
    )
    assert coordinator._conversion_loss(record, yesterday, plan.state.limits) == (
        None,
        None,
    )


def test_no_battery_cost_incomplete_with_a_missing_soc_step(sealable) -> None:
    """AC-2: a SoC step missing after quarter 0 is incomplete."""
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    record.soc[20] = None
    assert coordinator._no_battery_cost(record, yesterday, plan.state.limits) == (
        None,
        "incomplete_quarters",
    )


async def test_sealed_row_carries_conversion_loss_and_runs_the_sum_check(
    sealable,
) -> None:
    """The real seal path stores the information line and the check result."""
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    record = coordinator.store.days[yesterday]
    # import 1.0 + export 0.5 - wear 0.4 + stored 0.1 = 1.2
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.2, 96, 0.0, True, None, 10.0, 0)
    ]
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(iso)
    _kwh, eur = coordinator._conversion_loss(record, yesterday, plan.state.limits)
    assert eur > 0
    assert row["conversion_loss_eur"] == pytest.approx(eur)
    assert row["gross_cash_saving_eur"] == pytest.approx(1.5 + eur)
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["stored_value_eur"] == pytest.approx(0.1)
    assert row["net_result_eur"] == pytest.approx(1.2)
    assert row["sum_check"] == "ok"
    assert "sum_check" not in row["reasons"]


async def test_sealed_row_carries_the_load_basis_offset(sealable) -> None:
    """The offset is house-load minus AC-load no-battery cash; nothing else moves."""
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    limits = plan.state.limits
    record = coordinator.store.days[yesterday]
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.2, 96, 0.0, True, None, 10.0, 0)
    ]
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(iso)
    house = coordinator._day_realized_window(record, yesterday, limits)
    ac = coordinator._day_realized_window(record, yesterday, limits, ac_load=True)
    expected = (
        house.realized_no_battery_net_cash_eur - ac.realized_no_battery_net_cash_eur
    )
    assert row["load_basis_offset_eur"] == pytest.approx(expected)
    assert row["load_basis_offset_eur"] != 0
    # No basis moved.
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["net_result_eur"] == pytest.approx(1.2)
    assert row["cost_without_battery_eur"] == pytest.approx(
        ac.realized_no_battery_net_cash_eur
    )
    assert row["sum_check"] == "ok"
    assert row["gross_cash_saving_eur"] == pytest.approx(
        row["cash_saving_eur"] + row["conversion_loss_eur"]
    )
    assert (
        row["gross_cash_saving_eur"]
        - row["conversion_loss_eur"]
        - row["wear_eur"]
        + row["stored_value_eur"]
    ) == pytest.approx(row["net_result_eur"])
    assert "load_basis_offset_eur" not in row["reasons"]


def _quarter_diffs(coordinator, iso, entries):
    """Put ``entries`` (kwh, eur) as ``quarter_history`` quarters of ``iso``."""
    quarters = {
        f"{iso}T{i // 4:02d}:{i % 4 * 15:02d}:00+00:00": {
            "meter_basis_diff_kwh": kwh,
            "meter_basis_diff_eur": eur,
        }
        for i, (kwh, eur) in enumerate(entries)
    }
    store = coordinator.evidence_store
    real = store.get_day

    def get_day(day):
        if day == iso:
            return {**(real(day) or {}), "quarter_history": {"quarters": quarters}}
        return real(day)

    store.get_day = get_day


async def _seal_with_diffs(sealable, entries):
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.2, 96, 0.0, True, None, 10.0, 0)
    ]
    _quarter_diffs(coordinator, iso, entries)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    return coordinator.finance_day_store.get_row(iso)


async def test_sealed_row_sums_the_quarter_meter_basis_diffs(sealable) -> None:
    """AC-1/AC-3: 96 quarters of 0.01 kWh give 0.96 kWh; no result moves."""
    row = await _seal_with_diffs(sealable, [(0.01, 0.0025)] * 96)
    assert row["meter_basis_diff_kwh"] == pytest.approx(0.96)
    assert row["meter_basis_diff_eur"] == pytest.approx(0.24)
    # Same values as test_sealed_row_carries_the_load_basis_offset (no diffs).
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["net_result_eur"] == pytest.approx(1.2)
    assert row["sum_check"] == "ok"


async def test_sealed_row_skips_quarters_without_a_meter_basis_diff(sealable) -> None:
    row = await _seal_with_diffs(sealable, [(0.5, 0.1), (None, None), (-0.2, -0.04)])
    assert row["meter_basis_diff_kwh"] == pytest.approx(0.3)
    assert row["meter_basis_diff_eur"] == pytest.approx(0.06)


@pytest.mark.parametrize("entries", [[], [(None, None)] * 4])
async def test_sealed_row_without_quarter_diffs_holds_none_not_zero(
    sealable, entries
) -> None:
    """AC-2: no quarter value gives None for both fields."""
    row = await _seal_with_diffs(sealable, entries)
    assert row["meter_basis_diff_kwh"] is None
    assert row["meter_basis_diff_eur"] is None


_PAIRS = {
    "p1_import": (10.0, 14.0),
    "p1_export": (5.0, 6.0),
    "inv_import": (20.0, 23.0),
    "inv_export": (8.0, 8.5),
    "reasons": {},
}


def _patch_pairs(monkeypatch, pairs):
    from custom_components.alpha_ems_manager import coordinator as module

    calls = []

    async def fake(hass, coord, day):
        calls.append(day)
        return pairs

    monkeypatch.setattr(module, "day_counter_pairs", fake)
    return calls


async def test_sealed_row_takes_the_meter_basis_from_counters(
    sealable, monkeypatch
) -> None:
    """AC-1: no quarter value, four counter pairs: the counter difference."""
    calls = _patch_pairs(monkeypatch, _PAIRS)
    row = await _seal_with_diffs(sealable, [])
    # (4 - 1) - (3 - 0.5) = 0.5
    assert row["meter_basis_diff_kwh"] == pytest.approx(0.5)
    assert row["meter_basis_diff_eur"] is None  # no price known
    assert row["meter_basis_source"] == "counters"
    assert row["meter_basis_day_reason"] is None
    assert len(calls) == 1
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["net_result_eur"] == pytest.approx(1.2)


async def test_sealed_row_prices_the_counter_basis_with_the_mean_price(
    sealable, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager.coordinator import _day_meter_basis

    sections = {
        "quarter_history": {
            "quarters": {"a": {"price": 0.2}, "b": {"price": 0.4}, "c": {"price": None}}
        }
    }
    kwh, eur, source, reason = _day_meter_basis(sections, _PAIRS)
    assert (kwh, source, reason) == (pytest.approx(0.5), "counters", None)
    assert eur == pytest.approx(0.15)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"inv_export": None}, "no_counter"),
        ({"p1_import": (10.0, float("nan"))}, "no_counter"),
        ({"inv_import": (20.0, 1.0)}, "counter_reset"),
    ],
)
async def test_sealed_row_counter_gap_holds_none_with_a_reason(
    sealable, monkeypatch, change, reason
) -> None:
    """AC-2: a missing or reset counter gives None plus a reason, never 0."""
    _patch_pairs(monkeypatch, {**_PAIRS, **change})
    row = await _seal_with_diffs(sealable, [])
    assert row["meter_basis_diff_kwh"] is None
    assert row["meter_basis_diff_eur"] is None
    assert row["meter_basis_source"] is None
    assert row["meter_basis_day_reason"] == reason


async def test_sealed_row_counter_read_failure_holds_none(
    sealable, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    async def boom(hass, coord, day):
        raise RuntimeError("recorder gone")

    monkeypatch.setattr(module, "day_counter_pairs", boom)
    row = await _seal_with_diffs(sealable, [])
    assert row["meter_basis_diff_kwh"] is None
    assert row["meter_basis_day_reason"] == "no_counter"


async def test_quarter_sum_wins_over_counters(sealable, monkeypatch) -> None:
    """AC-3: quarter values keep the quarter sum; the counters never feed it.

    Since #4874 the counters are read once at sealing for the record-only P1
    delta columns (the old contract was "not even read"). The read never
    reaches the meter basis: the quarter sum, its source and the 0.96 kWh stay.
    """
    calls = _patch_pairs(monkeypatch, _PAIRS)
    row = await _seal_with_diffs(sealable, [(0.01, 0.0025)] * 96)
    assert row["meter_basis_diff_kwh"] == pytest.approx(0.96)
    assert row["meter_basis_source"] == "quarters"
    assert row["meter_basis_day_reason"] is None
    assert len(calls) == 1  # one read, for the P1 delta columns only
    assert row["p1_import_delta_kwh"] == pytest.approx(4.0)
    assert row["p1_export_delta_kwh"] == pytest.approx(1.0)


@pytest.mark.parametrize("pairs", [{"reasons": {}}, _PAIRS])
async def test_counters_leave_the_plan_and_the_sums_unchanged(
    sealable, monkeypatch, pairs
) -> None:
    """AC-4: the plan input and every sum equal the no-counter constants."""
    _coordinator, plan, _yesterday, _today = sealable
    before = repr(plan)
    _patch_pairs(monkeypatch, pairs)
    row = await _seal_with_diffs(sealable, [])
    assert repr(plan) == before
    # Same values as test_sealed_row_carries_the_load_basis_offset (no counters).
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["net_result_eur"] == pytest.approx(1.2)
    assert row["sum_check"] == "ok"
    assert row["gross_cash_saving_eur"] == pytest.approx(
        row["cash_saving_eur"] + row["conversion_loss_eur"]
    )


def test_day_meter_basis_diff_tolerates_bad_sections() -> None:
    from custom_components.alpha_ems_manager.coordinator import _day_meter_basis_diff

    for bad in (
        None,
        {},
        {"quarter_history": None},
        {"quarter_history": {"quarters": []}},
    ):
        assert _day_meter_basis_diff(bad) == (None, None)
    nan = {
        "quarter_history": {"quarters": {"a": {"meter_basis_diff_kwh": float("nan")}}}
    }
    assert _day_meter_basis_diff(nan) == (None, None)


def _quarter_standby(coordinator, iso, entries):
    """Put ``entries`` (charge, discharge, command, price) as quarters of ``iso``."""
    quarters = {
        f"{iso}T{i // 4:02d}:{i % 4 * 15:02d}:00+00:00": {
            "raw_battery_charge_kwh": charge,
            "raw_battery_discharge_kwh": discharge,
            "raw_battery_command": command,
            "price": price,
        }
        for i, (charge, discharge, command, price) in enumerate(entries)
    }
    store = coordinator.evidence_store
    real = store.get_day

    def get_day(day):
        if day == iso:
            return {**(real(day) or {}), "quarter_history": {"quarters": quarters}}
        return real(day)

    store.get_day = get_day


async def _seal_with_standby(sealable, entries):
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.2, 96, 0.0, True, None, 10.0, 0)
    ]
    _quarter_standby(coordinator, iso, entries)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    return coordinator.finance_day_store.get_row(iso)


async def test_sealed_row_carries_the_battery_standby(sealable) -> None:
    """AC-1/AC-3/AC-6: 0.43 charge, 0.41 discharge at 0.30 give 0.02 / +0.006."""
    row = await _seal_with_standby(
        sealable,
        [
            (0.43, 0.0, False, 0.30),
            (0.0, 0.41, False, 0.30),
            # A quarter with an EMS command contributes nothing.
            (5.0, 0.0, True, 0.30),
            # No raw flow: not counted.
            (None, None, None, 0.30),
        ],
    )
    assert row["battery_standby_kwh"] == pytest.approx(0.02)
    assert row["battery_standby_eur"] == pytest.approx(0.006)
    # Same values as test_sealed_row_carries_the_load_basis_offset.
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["net_result_eur"] == pytest.approx(1.2)
    assert row["sum_check"] == "ok"
    # AC-2: same sign as the conversion loss for a net-charging day.
    assert row["conversion_loss_eur"] > 0
    assert row["battery_standby_eur"] > 0


async def test_sealed_row_net_discharging_standby_is_clamped(sealable) -> None:
    """A negative net is clamped to 0.0 with its EUR; the raw net is kept."""
    row = await _seal_with_standby(sealable, [(0.1, 0.4, False, 0.30)])
    assert row["battery_standby_kwh"] == 0.0
    assert row["battery_standby_eur"] == 0.0
    assert row["battery_standby_negative_net_kwh"] == pytest.approx(-0.3)
    # The raw EUR (-0.3 kWh at 0.30) reaches the sealed row via the call site.
    assert row["battery_standby_negative_net_eur"] == pytest.approx(-0.09)
    # Information only: the sums and the check are those of the positive case.
    assert row["cash_saving_eur"] == pytest.approx(1.5)
    assert row["net_result_eur"] == pytest.approx(1.2)
    assert row["sum_check"] == "ok"
    assert row["battery_standby_unknown_quarters"] == 0
    assert row["battery_standby_unknown_reason"] is None


async def test_sealed_row_carries_unknown_standby_quarters(sealable) -> None:
    """A command-free quarter without a discharge figure is unknown, not 0."""
    row = await _seal_with_standby(
        sealable, [(0.43, 0.0, False, 0.30), (0.0, None, False, 0.30)]
    )
    assert row["battery_standby_kwh"] == pytest.approx(0.43)
    assert row["battery_standby_unknown_quarters"] == 1
    assert row["battery_standby_unknown_reason"] == "no_flow_data"


@pytest.mark.parametrize(
    "entries",
    [[], [(None, None, None, 0.3)] * 3, [(1.0, 0.0, True, 0.3)] * 3],
)
async def test_sealed_row_without_raw_values_holds_none_not_zero(
    sealable, entries
) -> None:
    """AC-3/AC-4: no contributing quarter gives None, not 0."""
    row = await _seal_with_standby(sealable, entries)
    assert row["battery_standby_kwh"] is None
    assert row["battery_standby_eur"] is None


async def test_sealed_row_missing_price_blanks_only_the_eur(sealable) -> None:
    """AC-5: one unpriced contributing quarter gives eur None, kWh stays."""
    row = await _seal_with_standby(
        sealable, [(0.43, 0.0, False, 0.30), (0.0, 0.41, False, None)]
    )
    assert row["battery_standby_kwh"] == pytest.approx(0.02)
    assert row["battery_standby_eur"] is None


def test_day_battery_standby_tolerates_bad_sections() -> None:
    from custom_components.alpha_ems_manager.coordinator import _day_battery_standby

    for bad in (
        None,
        {},
        {"quarter_history": None},
        {"quarter_history": {"quarters": []}},
    ):
        assert _day_battery_standby(bad) == (None, None)
    nan = {
        "quarter_history": {
            "quarters": {
                "a": {
                    "raw_battery_command": False,
                    "raw_battery_charge_kwh": float("nan"),
                    "raw_battery_discharge_kwh": 0.0,
                    "price": 0.3,
                }
            }
        }
    }
    assert _day_battery_standby(nan) == (None, None)


def test_load_basis_offset_is_the_loss_priced_per_quarter_regime(sealable) -> None:
    """Per quarter: house-load cash minus AC-load cash, by hand.

    A quarter that imports on both loads prices its loss at the import price, a
    quarter that exports on both at the export price, and a quarter that crosses
    from import to export blends the two. The offset is therefore not the loss at
    the import price alone.
    """
    coordinator, plan, yesterday, _today = sealable
    limits = plan.state.limits
    record = coordinator.store.days[yesterday]
    buy, sell, _basis = coordinator._prices_for_day(yesterday, record.interval_count)

    def cash(load: float, pv: float, i: int) -> float:
        return buy[i] * max(0.0, load - pv) - sell[i] * max(0.0, pv - load)

    expected = import_priced = 0.0
    regimes = set()
    for i in range(record.interval_count):
        house = record.total_load_at(i)
        pv = record.pv_at(i) or 0.0
        loss = _hand_loss_kwh(coordinator, record, limits, i)
        expected += cash(house, pv, i) - cash(max(0.0, house - loss), pv, i)
        import_priced += loss * buy[i]
        if loss > 0:
            regimes.add("import" if house - loss > pv else "export")
    assert regimes == {"import", "export"}
    offset = _load_basis_offset(coordinator, record, yesterday, limits)
    assert offset == pytest.approx(expected, abs=1e-3)
    assert offset != pytest.approx(import_priced, abs=0.01)


def test_load_basis_offset_is_zero_without_loss_and_none_without_window(
    sealable,
) -> None:
    coordinator, plan, yesterday, _today = sealable
    limits = plan.state.limits
    record = coordinator.store.days[yesterday]
    assert _load_basis_offset(coordinator, record, yesterday, limits) != 0
    # A lossless inverter: the AC load equals the house load.
    coordinator._inverter_eta = lambda: 1.0
    assert _load_basis_offset(coordinator, record, yesterday, limits) == pytest.approx(
        0.0, abs=1e-9
    )
    del coordinator._inverter_eta
    coordinator._prices_for_day = lambda *_a, **_k: None
    assert _load_basis_offset(coordinator, record, yesterday, limits) is None


async def test_sealed_row_with_a_failing_sum_check_is_still_stored(sealable) -> None:
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.211, 96, 0.0, True, None, 10.0, 0)
    ]
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(iso)
    assert row is not None
    assert row["sum_check"] == "failed"
    assert row["sum_check_diff_eur"] == pytest.approx(-0.011)
    assert row["reasons"]["sum_check"] == "sum_check_failed"


async def test_sealing_stores_ev_boiler_and_conversion_loss_kwh(sealable) -> None:
    """AC-2/AC-3: the real seal path writes the day's EV, boiler and loss kWh,
    and a gap in a source gives None with a reason, never 0."""
    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    record = coordinator.store.days[yesterday]
    store = coordinator.finance_day_store
    limits = plan.state.limits
    n = record.interval_count

    record.ev = [0.1 + 0.01 * (i % 5) for i in range(n)]
    record.role_kwh["boiler"] = [0.2 + 0.02 * (i % 3) for i in range(n)]
    record.final_benefit = None
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = dict(store.get_row(iso))
    assert row["ev_kwh"] == pytest.approx(sum(record.ev), abs=1e-9)
    assert row["boiler_kwh"] == pytest.approx(sum(record.role_kwh["boiler"]), abs=1e-9)
    loss = coordinator._conversion_loss(record, yesterday, limits)[0]
    assert loss is not None and loss > 0
    assert row["conversion_loss_kwh"] == pytest.approx(loss, abs=1e-9)

    # A None quarter in the EV series, no boiler series and no loss source.
    record.ev[3] = None
    record.role_kwh.pop("boiler")
    coordinator._conversion_loss = lambda *_a, **_k: (None, None)
    record.final_benefit = None
    store._days.pop(iso)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    gap = dict(store.get_row(iso))
    for name in ("ev_kwh", "boiler_kwh", "conversion_loss_kwh"):
        assert gap[name] is None, name
        assert gap["reasons"][name], name


async def test_sealing_adds_boiler_fields_and_changes_no_other_field(
    sealable, monkeypatch
) -> None:
    """The boiler series adds the three fields and leaves every other field of
    the sealed finance row byte-identical (compared with a seal without it)."""
    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    record = coordinator.store.days[yesterday]
    store = coordinator.finance_day_store

    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    without = dict(store.get_row(iso))
    assert without["boiler_kwh"] is None

    buy, _sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    record.role_kwh["boiler"] = [0.5] * record.interval_count
    record.final_benefit = None
    store._days.pop(iso)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    with_boiler = dict(store.get_row(iso))

    assert with_boiler["boiler_kwh"] == pytest.approx(0.5 * record.interval_count)
    assert with_boiler["boiler_cost_eur"] == pytest.approx(sum(0.5 * p for p in buy))
    mean = sum(buy) / len(buy)
    assert with_boiler["boiler_flat_cost_eur"] == pytest.approx(
        0.5 * record.interval_count * mean
    )
    boiler_keys = {
        "boiler_kwh",
        "boiler_cost_eur",
        "boiler_flat_cost_eur",
        "boiler_settlement",
        # The kWh split by device kind (``boiler_kwh_by_kind``) is a boiler field.
        "boiler_kwh_by_kind",
    }
    strip = lambda r: {  # noqa: E731
        k: (
            {rk: rv for rk, rv in v.items() if rk not in boiler_keys}
            if k == "reasons"
            else v
        )
        for k, v in r.items()
        if k not in boiler_keys
    }
    assert strip(with_boiler) == strip(without)


async def test_sealed_finance_row_counts_the_ev_once_in_the_load_basis(
    sealable,
) -> None:
    """The EV stays inside the house load of the day row; it is never taken out.

    The realised counterfactual runs on the whole household (EV included) next to
    ``grid_import_at``. Subtracting the EV there as well (``baseline_at``) would
    make the no-battery cost drop. Same day with and without EV samples must seal
    to the same no-battery cost.
    """
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    limits = plan.state.limits
    plain = coordinator.store.days[yesterday]
    with_ev = DayRecord(day=yesterday, tz_key=TZ)
    for index in range(with_ev.interval_count):
        with_ev.record_interval(
            index,
            measured_kwh=0.25,
            ev_kwh=0.1,
            ev_expected=True,
            pv_kwh=plain.pv_at(index),
            grid_import_kwh=plain.grid_import_at(index),
            grid_export_kwh=plain.grid_export_at(index),
            soc_percent=plain.soc[index],
        )
    coordinator.store.days[yesterday] = with_ev
    series = coordinator._realized_series(with_ev, ([0.2] * 96, [0.1] * 96), limits)
    # House 0.25 incl. EV 0.1: the load basis is 0.25, not 0.25 - 0.1.
    assert all(v == pytest.approx(0.25) for v in series["load_kwh"])
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.2, 96, 0.0, True, None, 10.0, 0)
    ]
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(iso)
    expected, reason = coordinator._no_battery_cost(plain, yesterday, limits)
    assert reason == "" and expected is not None
    assert row["cost_without_battery_eur"] == pytest.approx(expected)


async def _seal_idle_day(sealable, monkeypatch, quarter):
    """Seal an idle day with flows, a standby quarter and ``quarter`` extras."""
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(
            iso,
            -0.30,
            0.0,
            -0.03,
            0.0,
            -0.33,
            96,
            0.0,
            True,
            None,
            10.0,
            0,
            import_kwh=3.0,
            export_kwh=0.5,
            load_kwh=3.2,
            pv_kwh=1.0,
            charge_dc_kwh=0.2,
            discharge_dc_kwh=0.1,
        )
    ]
    monkeypatch.setattr(coordinator, "_conversion_loss", lambda *a: (0.02, 0.04))
    quarters = {f"{iso}T00:00:00+00:00": {**quarter, "price": 0.30}}
    store = coordinator.evidence_store
    real = store.get_day
    store.get_day = lambda day: (
        {**(real(day) or {}), "quarter_history": {"quarters": quarters}}
        if day == iso
        else real(day)
    )
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    return coordinator.finance_day_store.get_row(iso)


async def test_sealed_idle_row_nets_the_standby_and_the_meter_diff(
    sealable, monkeypatch
) -> None:
    """AC-2/AC-3/AC-6: the real day close nets both named lines."""
    row = await _seal_idle_day(
        sealable,
        monkeypatch,
        {
            "raw_battery_charge_kwh": 0.4,
            "raw_battery_discharge_kwh": 0.0,
            "raw_battery_command": False,
            "meter_basis_diff_kwh": 0.15,
            "meter_basis_diff_eur": 9.0,
        },
    )
    assert row["battery_standby_eur"] == pytest.approx(0.12)
    assert row["battery_standby_kwh"] == pytest.approx(0.4)
    assert row["idle_residual_eur"] == pytest.approx(0.11)
    assert row["idle_residual_kwh"] == pytest.approx(0.03)
    assert "idle_residual_eur" not in row["reasons"]
    assert "idle_residual_kwh" not in row["reasons"]


async def test_sealed_idle_row_without_the_lines_stays_raw(
    sealable, monkeypatch
) -> None:
    """AC-4/AC-6: no standby and no meter diff give raw values and the codes."""
    row = await _seal_idle_day(sealable, monkeypatch, {})
    assert row["idle_residual_eur"] == pytest.approx(0.23)
    assert row["idle_residual_kwh"] == pytest.approx(0.18)
    assert row["reasons"]["idle_residual_eur"] == "standby_not_netted"
    assert row["reasons"]["idle_residual_kwh"] == "meter_diff_not_netted"


async def test_sealing_settles_planned_against_measured_boiler(sealable) -> None:
    """The real seal path calls the settlement with the day's own prices."""
    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    record = coordinator.store.days[yesterday]
    store = coordinator.finance_day_store
    n = record.interval_count
    buy, _sell, _ = coordinator._prices_for_day(yesterday, n)

    # No plan stored: no settlement, a measured series alone is not enough.
    # Since #4120 the row states why (reason, no figures) instead of None.
    record.role_kwh["boiler"] = [0.5] * n
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    assert store.get_row(iso).get("boiler_settlement") == {
        "coverage": None,
        "reason": "no_plan",
    }

    record.boiler_planned_kwh = [0.25] * n
    record.final_benefit = None
    store._days.pop(iso)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    got = store.get_row(iso)["boiler_settlement"]
    assert got["reference"] == "reference_measured"
    assert got["planned_kwh"] == pytest.approx(0.25 * n)
    assert got["measured_kwh"] == pytest.approx(0.5 * n)
    assert got["planned_eur"] == pytest.approx(sum(0.25 * p for p in buy))
    assert got["measured_eur"] == pytest.approx(sum(0.5 * p for p in buy))
    assert got["delta_eur"] == pytest.approx(sum(0.25 * p for p in buy))
    assert got["overlap_kwh"] == pytest.approx(0.25 * n)
    assert got["coverage"] == pytest.approx(1.0)


async def test_sealed_row_stores_the_no_solar_no_battery_cost(sealable) -> None:
    """The real seal path stores the AC-load reference cost, other fields intact."""
    from custom_components.alpha_ems_manager.ems_runner import SealedDay

    coordinator, plan, yesterday, today = sealable
    iso = yesterday.isoformat()
    record = coordinator.store.days[yesterday]
    coordinator.ems_shadow.net_return._sealed_days = [
        SealedDay(iso, 1.0, 0.5, -0.4, 0.1, 1.2, 96, 0.0, True, None, 10.0, 0)
    ]
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(iso)
    buy, sell, _ = coordinator._prices_for_day(yesterday, record.interval_count)
    series = coordinator._realized_series(
        record, (buy, sell), plan.state.limits, ac_load=True
    )
    expected = sum(
        load * buy[i]
        for i, load in enumerate(series["load_kwh"])
        if i not in coordinator._day_gap_indexes(record)
    )
    assert expected > 0
    assert row["cost_no_solar_no_battery_eur"] == pytest.approx(expected)
    assert "cost_no_solar_no_battery_eur" not in row["reasons"]
    assert row["cost_no_solar_no_battery_eur"] != pytest.approx(
        row["cost_without_battery_eur"]
    )


async def test_sealed_row_export_revenue_reason_no_prices(sealable) -> None:
    """No prices for the day: the empty export revenue says no_prices (AC-3)."""
    coordinator, plan, yesterday, today = sealable
    # ``_day_realized_window`` is None only when the day has no prices. Only the
    # AC-load window of the row is emptied; the benefit seal keeps its window.
    real = coordinator._day_realized_window

    def window(record, day, limits, ac_load=False):
        return None if ac_load else real(record, day, limits, ac_load=ac_load)

    coordinator._day_realized_window = window
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(yesterday.isoformat())
    assert row["export_revenue_eur"] is None
    assert row["reasons"]["export_revenue_eur"] == "no_prices"


async def test_sealed_row_export_revenue_reason_incomplete_quarters(
    sealable,
) -> None:
    """An unpriced quarter: the empty export revenue says incomplete_quarters."""
    coordinator, plan, yesterday, today = sealable
    record = coordinator.store.days[yesterday]
    buy, sell, basis = coordinator._prices_for_day(yesterday, record.interval_count)
    sell = list(sell)
    sell[7] = None
    coordinator._prices_for_day = lambda *_a, **_k: (buy, sell, basis)
    assert await coordinator.async_seal_finalizable_days(plan, today) == 1
    row = coordinator.finance_day_store.get_row(yesterday.isoformat())
    assert row["export_revenue_eur"] is None
    assert row["reasons"]["export_revenue_eur"] == "incomplete_quarters"


def test_no_solar_no_battery_cost_none_with_reason_for_unpriced_quarter(
    sealable,
) -> None:
    coordinator, plan, yesterday, _today = sealable
    record = coordinator.store.days[yesterday]
    buy, sell, basis = coordinator._prices_for_day(yesterday, record.interval_count)
    buy = list(buy)
    buy[7] = None
    coordinator._prices_for_day = lambda *_a, **_k: (buy, sell, basis)
    value, reason = coordinator._no_solar_no_battery_cost(
        record, yesterday, plan.state.limits
    )
    assert value is None
    assert reason == "incomplete_quarters"
    coordinator._prices_for_day = lambda *_a, **_k: None
    assert coordinator._no_solar_no_battery_cost(
        record, yesterday, plan.state.limits
    ) == (None, "no_prices")
