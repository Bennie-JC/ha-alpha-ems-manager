"""Daily hindsight evaluation: record shape, labels, wiring, restart, prices."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("highspy")

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from custom_components.alpha_ems_manager.ems.insight import daily_evaluation as de
from custom_components.alpha_ems_manager.ems.insight.missed import MissedReport
from custom_components.alpha_ems_manager.ems.tariffs.all_in import AllInPriceService
from custom_components.alpha_ems_manager.ems.tariffs.from_options import TariffOptions
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runtime import missed as missed_mod
from custom_components.alpha_ems_manager.storage import DayRecord, interval_start_utc

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 6, 1)


class _Hass:
    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        return func(*args)


class _Evidence:
    def __init__(self) -> None:
        self.days: dict[str, dict[str, Any]] = {}

    def merge_section(self, day: str, section: str, payload: dict[str, Any]) -> bool:
        self.days.setdefault(day, {})[section] = payload
        return True


def _record(day: date, n: int) -> DayRecord:
    record = DayRecord(day=day, tz_key=str(TZ), interval_count=n)
    for i in range(n):
        load = 0.5 if i % 4 < 2 else 0.1
        record.record_interval(
            i,
            measured_kwh=load,
            ev_kwh=None,
            ev_expected=False,
            soc_percent=50.0,
            pv_kwh=0.0,
            grid_import_kwh=load,
            grid_export_kwh=0.0,
        )
    return record


def _price(i: int) -> tuple[float, float]:
    return (0.10, 0.05) if i % 8 < 4 else (0.40, 0.05)


def _coord(day: date, n: int, *, captured: bool = True, rows: Any = None) -> Any:
    prices = {interval_start_utc(day, i, TZ): _price(i) for i in range(n)}
    return SimpleNamespace(
        hass=_Hass(),
        insight_reports={},
        _day_prices={day: prices} if captured else {},
        store=SimpleNamespace(days={day: _record(day, n)}),
        evidence_store=_Evidence(),
        display_price_rows=(lambda: rows) if rows is not None else (lambda: []),
        entry=SimpleNamespace(
            data={},
            # no usable investment: the 0.06 fallback wear this fixture was built on
            options={
                CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0,
                "battery_investment_eur": 0.0,
            },
        ),
        config=SimpleNamespace(
            battery_capacity_kwh=2.0,
            battery_min_soc_percent=0.0,
            battery_max_charge_kw=2.0,
            battery_max_discharge_kw=2.0,
            battery_round_trip_efficiency_percent=100.0,
        ),
    )


def _close(coord: Any, day: date) -> dict[str, Any] | None:
    asyncio.run(missed_mod.async_close_day(coord, day, TZ))
    return coord.evidence_store.days.get(day.isoformat(), {}).get("evaluation")


def test_closed_day_writes_all_fields_with_labels_and_second_close_replaces() -> None:
    coord = _coord(DAY, 96)
    rec = _close(coord, DAY)
    assert rec is not None
    for name in ("realised_cost_eur", "hindsight_cost_eur", "baseline_cost_eur"):
        assert isinstance(rec[name]["value"], float) and rec[name]["label"]
    assert rec["lp_objective_eur"]["label"] == "model"
    assert rec["bound_label"] == "near_upper_bound"
    assert rec["steps"] == 96
    # AC-5: end SoC per variant.
    assert set(rec["end_soc_kwh"]) == {"realised", "hindsight", "baseline"}
    assert all("value" in v for v in rec["end_soc_kwh"].values())
    # AC-3: regret is realised minus hindsight and not below the tolerance.
    regret = rec["regret_eur"]["value"]
    assert regret == pytest.approx(
        rec["realised_cost_eur"]["value"] - rec["hindsight_cost_eur"]["value"],
        abs=1e-5,
    )
    assert regret >= -de.REGRET_TOLERANCE_EUR and rec["flags"] == []
    coord.store.days[DAY] = _record(DAY, 96)
    coord._day_prices[DAY] = {
        interval_start_utc(DAY, i, TZ): (0.2, 0.05) for i in range(96)
    }
    second = _close(coord, DAY)
    assert second != rec
    assert list(coord.evidence_store.days) == [DAY.isoformat()]


def test_settlement_assumptions_stored_once() -> None:
    coord = _coord(DAY, 96)
    rec = _close(coord, DAY)
    assert rec is not None
    one = rec["assumptions"]
    assert set(one) == {
        "round_trip_percent",
        "round_trip_source",
        "wear_eur_per_dc_kwh",
        "wear_source",
    }
    # One set per record: no figure repeats it.
    for name in ("realised_cost_eur", "hindsight_cost_eur", "baseline_cost_eur"):
        assert "assumptions" not in rec[name]
    given = {"round_trip_percent": 88.0, "wear_eur_per_dc_kwh": 0.02}
    report = MissedReport(1.0, 2.0, 1.0, 1.0, 1.0, 1.0, "near-upper-bound")
    built = de.build_record(report, 0.5, 1.0, 96, assumptions=given)
    assert built["assumptions"] == given
    assert "assumptions" not in de.build_record(report, 0.5, 1.0, 96)
    assert "assumptions" not in de.not_computed_record("x")
    bare = de.not_computed_record("x")
    assert "coverage_quarters" not in bare and "min_coverage_quarters" not in bare
    counted = de.not_computed_record(
        "x", coverage_quarters=89, min_coverage_quarters=90
    )
    assert counted["coverage_quarters"] == 89
    assert counted["min_coverage_quarters"] == 90
    zero = de.not_computed_record("x", coverage_quarters=0)
    assert zero["coverage_quarters"] == 0 and "min_coverage_quarters" not in zero


@pytest.mark.parametrize(
    ("day", "n"),
    [(date(2026, 3, 29), 92), (date(2026, 6, 1), 96), (date(2026, 10, 25), 100)],
)
def test_short_normal_and_long_days_close(day: date, n: int) -> None:
    rec = _close(_coord(day, n), day)
    assert rec is not None and rec["steps"] == n
    assert "value" in rec["regret_eur"]


def test_missing_prices_are_not_computed_with_reason_never_zero() -> None:
    coord = _coord(DAY, 96, captured=False)
    rec = _close(coord, DAY)
    assert rec is not None
    for name in ("realised_cost_eur", "hindsight_cost_eur", "regret_eur"):
        assert rec[name] == {"label": "not computed", "reason": "no_prices"}
    assert rec["end_soc_kwh"]["realised"]["label"] == "not computed"


def test_one_missing_quarter_is_a_partial_evaluation() -> None:
    coord = _coord(DAY, 96)
    coord.store.days[DAY].soc[10] = None
    rec = _close(coord, DAY)
    assert rec is not None
    assert rec["realised_cost_eur"]["label"] == "derived"
    assert rec["coverage_quarters"] == 95 and rec["steps"] == 95
    assert "partial_coverage" in rec["flags"]


def test_complete_day_is_not_partial() -> None:
    rec = _close(_coord(DAY, 96), DAY)
    assert rec["coverage_quarters"] == 96
    assert "partial_coverage" not in rec["flags"]


def test_failed_day_still_stores_assumptions() -> None:
    coord = _coord(DAY, 96)
    for i in range(7):
        coord.store.days[DAY].soc[i] = None
    rec = _close(coord, DAY)
    assert rec["assumptions"]


def test_missing_soc_is_not_computed_with_reason() -> None:
    coord = _coord(DAY, 96)
    for i in range(7):  # 89 covered quarters, below the minimum of 90
        coord.store.days[DAY].soc[i] = None
    rec = _close(coord, DAY)
    assert rec is not None
    assert rec["realised_cost_eur"] == {
        "label": "not computed",
        "reason": "incomplete_inputs",
    }


def test_negative_regret_is_flagged_and_not_clipped() -> None:
    report = MissedReport(1.0, 1.5, -0.5, 0.0, 1.0, 1.0, "near-upper-bound")
    rec = de.build_record(report, None, None, 96)
    assert rec["regret_eur"]["value"] == pytest.approx(-0.5)
    assert rec["flags"] == [de.FLAG_TOLERANCE_EXCEEDED]
    assert rec["baseline_cost_eur"] == {
        "label": "not computed",
        "reason": "no_baseline",
    }
    small = de.build_record(
        MissedReport(1.0, 1.005, -0.005, 0.0, 1.0, 1.0, "near-upper-bound"),
        0.5,
        1.0,
        96,
    )
    assert small["flags"] == [] and small["regret_eur"]["value"] == pytest.approx(
        -0.005
    )


def test_same_physics_labels_upper_bound() -> None:
    report = MissedReport(1.0, 0.5, 0.5, 0.0, 1.0, 1.0, "upper-bound")
    assert de.build_record(report, 0.0, 1.0, 4, same_physics=True)["bound_label"] == (
        de.BOUND_UPPER
    )


def _priced_rows(day: date, n: int, options: TariffOptions) -> list[Any]:
    starts = [interval_start_utc(day, i, TZ) for i in range(n)]
    market = [0.05 if i % 8 < 4 else 0.30 for i in range(n)]
    rows = AllInPriceService.quarters(market, starts, options, TZ)
    return [(r.start, r.market, r.import_price, r.export_price) for r in rows]


@pytest.mark.parametrize(
    ("day", "fee_applies"),
    [(date(2026, 6, 1), False), (date(2027, 6, 1), True)],
)
def test_fallback_prices_use_price_options_fee_in_both_regimes(
    day: date, fee_applies: bool
) -> None:
    rules_from = date(2027, 1, 1)

    def cost(fee: float) -> float:
        opts = TariffOptions(
            rules_from=rules_from,
            energy_tax_eur_kwh=0.1,
            feed_in_fee_eur_kwh=fee,
        )
        coord = _coord(day, 96, captured=False, rows=_priced_rows(day, 96, opts))
        rec = _close(coord, day)
        assert rec is not None
        return rec["hindsight_cost_eur"]["value"]

    # The per-kWh fee comes through the priced rows: under 2026 netting it does
    # not apply, from the 2027 regime on it changes the cost.
    assert (cost(0.0) != cost(0.05)) is fee_applies


def test_fallback_rows_of_other_days_are_ignored() -> None:
    other = date(2026, 6, 2)
    opts = TariffOptions(rules_from=date(2027, 1, 1))
    coord = _coord(DAY, 96, captured=False, rows=_priced_rows(other, 96, opts))
    rec = _close(coord, DAY)
    assert rec is not None and rec["realised_cost_eur"]["reason"] == "no_prices"


async def test_record_is_read_from_the_store_after_restart(
    hass: HomeAssistant,
) -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    store = EmsEvidenceStore(hass, "e1", 400, now=lambda: now)
    await store.async_load()
    coord = _coord(DAY, 96)
    coord.evidence_store = store
    coord.hass = SimpleNamespace(async_add_executor_job=lambda f, *a: _done(f(*a)))
    await missed_mod.async_close_day(coord, DAY, TZ)
    await store.async_flush()
    fresh = EmsEvidenceStore(hass, "e1", 400, now=lambda: now)
    await fresh.async_load()
    # No insight_reports in the fresh coordinator: the store is the only source.
    rec = de.read_record(fresh.get_day(DAY.isoformat()))
    assert rec == de.read_record(store.get_day(DAY.isoformat()))
    assert rec is not None and "value" in rec["regret_eur"]
    assert fresh.section_count("evaluation") == 1


async def _done(value: Any) -> Any:
    return value


def test_build_record_flags_partial_coverage_only_below_day_quarters() -> None:
    report = MissedReport(1.0, 2.0, 1.0, 1.0, 1.0, 1.0, "near-upper-bound")
    part = de.build_record(report, 1.0, 1.0, 95, coverage_quarters=95, day_quarters=96)
    assert part["coverage_quarters"] == 95 and "partial_coverage" in part["flags"]
    full = de.build_record(report, 1.0, 1.0, 96, coverage_quarters=96, day_quarters=96)
    assert full["coverage_quarters"] == 96 and "partial_coverage" not in full["flags"]
    assert "coverage_quarters" not in de.build_record(report, 1.0, 1.0, 96)


def test_build_record_costs_are_negative_returns() -> None:
    report = MissedReport(
        perfect_eur=2.5,
        realised_eur=1.75,
        lost_eur=0.75,
        lp_objective_eur=0.0,
        end_soc_actual_kwh=1.0,
        end_soc_perfect_kwh=1.0,
        bound_label="near-upper-bound",
    )
    rec = de.build_record(report, 1.0, 1.0, 96)
    assert rec["realised_cost_eur"]["value"] == -report.realised_eur
    assert rec["hindsight_cost_eur"]["value"] == -report.perfect_eur
    assert rec["baseline_cost_eur"]["value"] == -1.0


def _hb_report(perfect: float, soc: float | None = 5.0) -> MissedReport:
    return MissedReport(
        perfect_eur=perfect,
        realised_eur=0.0,
        lost_eur=perfect,
        lp_objective_eur=0.0,
        end_soc_actual_kwh=1.0,
        end_soc_perfect_kwh=soc,
        bound_label="near-upper-bound",
    )


def test_hindsight_worse_than_baseline_flag_and_tolerance_edge() -> None:
    flag = de.FLAG_HINDSIGHT_WORSE_THAN_BASELINE
    # Returns: hindsight 0.38 < baseline 0.44 -> cost -0.38 > -0.44: flagged.
    worse = de.build_record(_hb_report(0.38), 0.44, 2.0, 96)
    assert flag in worse["flags"]
    # Within tolerance (gap exactly the tolerance) and better: not flagged.
    edge = de.build_record(_hb_report(0.43), 0.44, 2.0, 96, tolerance_eur=0.01)
    assert flag not in edge["flags"]
    better = de.build_record(_hb_report(0.50), 0.44, 2.0, 96)
    assert flag not in better["flags"]
    assert flag not in de.build_record(_hb_report(0.38), None, None, 96)["flags"]


def test_hindsight_vs_baseline_gaps_and_none_never_zero() -> None:
    rec = de.build_record(_hb_report(0.38, soc=5.0), 0.44, 2.0, 96)
    assert rec["hindsight_vs_baseline"]["end_soc_gap_kwh"] == 3.0
    assert abs(rec["hindsight_vs_baseline"]["cost_gap_eur"] - 0.06) < 1e-9
    assert rec["hindsight_cost_eur"]["value"] == -0.38
    assert rec["baseline_cost_eur"]["value"] == -0.44
    none = de.build_record(_hb_report(0.38, soc=None), None, None, 96)
    assert none["hindsight_vs_baseline"] == {
        "cost_gap_eur": None,
        "end_soc_gap_kwh": None,
    }


def test_not_computed_record_has_no_hindsight_vs_baseline() -> None:
    rec = de.not_computed_record("x")
    assert "hindsight_vs_baseline" not in rec and rec["flags"] == []
