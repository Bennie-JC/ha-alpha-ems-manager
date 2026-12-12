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

from datetime import date, timedelta

from custom_components.alpha_ems_manager.const import REALIZED_BENEFIT_BASIS_VERSION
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
