"""Realised savings sensors: sealed days of the measured ledger, never a plan.

All data is synthetic. The figures are derived by hand in the comments.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.data_provider.reasons import (
    REASON_CODES,
    REASON_LEGACY_BASELINE_PENDING,
    REASON_NO_DAY_DATA,
    REASON_NO_LEDGER_YET,
    REASON_NO_SELF_CONSUMPTION_BASELINE,
    REASON_NO_SOC_SOURCE,
)
from custom_components.alpha_ems_manager.data_provider.types import Kind
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight.accounting import StepFlow
from custom_components.alpha_ems_manager.ems.insight.baseline import (
    self_consumption_net_return,
    self_consumption_realised_by_day,
    simulate_self_consumption_flows,
)
from custom_components.alpha_ems_manager.net_return import (
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows
from custom_components.alpha_ems_manager.sensor import SENSORS
from custom_components.alpha_ems_manager.sensor_provider import (
    SAVINGS_NO_BATTERY_KEY,
    SAVINGS_SELF_CONSUMPTION_KEY,
    UNAVAILABLE_REASONS,
    ledger_basis_saving,
    realised_savings,
    sealed_wear_rate_range,
    unavailable_reason,
)

TZ = ZoneInfo("Europe/Amsterdam")
SENSOR_BY_KEY = {d.key: d for d in SENSORS}
T0 = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
SPEC = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.95,
    max_charge_kw=5.0,
    max_discharge_kw=5.0,
    bands=(EfficiencyBand(5.0, 0.9, 0.9),),
)
WEAR = 0.1  # EUR per DC kWh discharged


def _flow(load, pv, imp=0.0, exp=0.0, soc_end=5.0, dt_h=1.0, start=T0):
    return StepFlow(start, dt_h, load, pv, imp, exp, 0.0, soc_end)


def _day(date, imp, exp, wear, sc=None, complete=True, soc_adjust=0.0, sc_total=...):
    # The baseline total defaults to its cash (no SoC change); ``None`` = legacy.
    total = sc if sc_total is ... else sc_total
    return SealedDay(
        date, imp, exp, wear, soc_adjust, imp + exp + wear + soc_adjust,
        96, 0.0, complete, sc, None, None, total,
    )  # fmt: skip


class _Store:
    def __init__(self, rows):
        self._rows = rows

    def rows(self):
        return list(self._rows)


def _row(date, base, real):
    return {
        "date": date,
        "plain_self_consumption_cost_eur": base,
        "actual_net_cost_eur": real,
    }


def _coordinator(days, *, plan=None, no_soc=False, rows=None):
    accumulator = SimpleNamespace(sealed_days=lambda: tuple(days), no_soc_source=no_soc)
    extra = {} if rows is None else {"finance_day_store": _Store(rows)}
    return SimpleNamespace(
        **extra,
        ems_shadow=SimpleNamespace(net_return=accumulator, last_plan_view=plan),
        lp_plan_view=lambda: plan,
    )


# --- the baseline, by hand ---------------------------------------------------


def test_discharge_step_includes_conversion_loss_and_wear():
    # Load 2 kWh, no PV, SoC 5 kWh, eta 0.9: DC out = 2 / 0.9 = 2.2222 kWh.
    flows = [_flow(load=2.0, pv=0.0)]
    sim = simulate_self_consumption_flows(flows, SPEC, 5.0)[0]
    assert sim.grid_import_kwh == pytest.approx(0.0)
    assert sim.discharge_dc_kwh == pytest.approx(2.0 / 0.9)
    assert sim.soc_end_kwh == pytest.approx(5.0 - 2.0 / 0.9)
    net = self_consumption_net_return(flows, [(0.30, 0.10)], SPEC, 5.0, WEAR)
    # Import saving 0.30 * 2 = 0.60; wear -0.1 * 2.2222 = -0.2222.
    assert net.import_saving_eur == pytest.approx(0.6)
    assert net.wear_eur == pytest.approx(-WEAR * 2.0 / 0.9)
    assert net.realized_eur == pytest.approx(0.6 - WEAR * 2.0 / 0.9)


def test_surplus_step_charges_and_never_trades():
    # PV 3, load 1: surplus 2 kWh is stored (SoC 5 -> 6.8), nothing exported.
    flows = [_flow(load=1.0, pv=3.0)]
    sim = simulate_self_consumption_flows(flows, SPEC, 5.0)[0]
    assert sim.grid_export_kwh == pytest.approx(0.0)
    assert sim.soc_end_kwh == pytest.approx(5.0 + 2.0 * 0.9)
    net = self_consumption_net_return(flows, [(0.30, 0.10)], SPEC, 5.0, WEAR)
    # The baseline would export 2 kWh at 0.10: the stored energy costs 0.20.
    assert net.export_gain_eur == pytest.approx(-0.2)
    assert net.wear_eur == pytest.approx(0.0)


def test_full_battery_exports_the_surplus_and_empty_battery_imports():
    sim = simulate_self_consumption_flows([_flow(1.0, 3.0), _flow(2.0, 0.0)], SPEC, 9.5)
    assert sim[0].grid_export_kwh == pytest.approx(2.0)
    assert sim[0].soc_end_kwh == pytest.approx(9.5)
    empty = simulate_self_consumption_flows([_flow(2.0, 0.0)], SPEC, 1.0)[0]
    assert empty.grid_import_kwh == pytest.approx(2.0)
    assert empty.discharge_dc_kwh == pytest.approx(0.0)


def test_realised_by_day_chains_the_measured_soc():
    day2 = T0 + timedelta(days=1)
    flows = [
        _flow(2.0, 0.0, soc_end=4.0, start=T0),
        _flow(2.0, 0.0, soc_end=3.0, start=day2),
    ]
    prices = [(0.30, 0.10)] * 2
    by_day = self_consumption_realised_by_day(flows, prices, SPEC, 5.0, WEAR, TZ)
    assert set(by_day) == {"2026-03-10", "2026-03-11"}
    # Day 2 starts from the measured SoC 4.0, not from the simulated 2.78.
    expected = 0.6 - WEAR * 2.0 / 0.9
    assert by_day["2026-03-10"].realized_eur == pytest.approx(expected)
    assert by_day["2026-03-11"].realized_eur == pytest.approx(expected)
    # Default stored value 0: the total is the cash.
    assert by_day["2026-03-11"].total_eur == pytest.approx(expected)


def test_realised_by_day_total_adds_the_simulated_soc_change_at_the_value():
    day2 = T0 + timedelta(days=1)
    flows = [
        _flow(2.0, 0.0, soc_end=4.0, start=T0),
        _flow(2.0, 0.0, soc_end=3.0, start=day2),
    ]
    prices = [(0.30, 0.10)] * 2
    value = 0.25
    by_day = self_consumption_realised_by_day(flows, prices, SPEC, 5.0, WEAR, TZ, value)
    sim1 = simulate_self_consumption_flows(flows[:1], SPEC, 5.0)[-1].soc_end_kwh
    sim2 = simulate_self_consumption_flows(flows[1:], SPEC, 4.0)[-1].soc_end_kwh
    d1, d2 = by_day["2026-03-10"], by_day["2026-03-11"]
    assert d1.total_eur == pytest.approx(d1.realized_eur + (sim1 - 5.0) * value)
    # Day 2 starts from the measured SoC 4.0.
    assert d2.total_eur == pytest.approx(d2.realized_eur + (sim2 - 4.0) * value)
    assert d1.total_eur < d1.realized_eur


def test_net_return_default_stored_value_keeps_the_cash_only_behaviour():
    flows = [_flow(2.0, 0.0)]
    prices = [(0.30, 0.10)]
    default = self_consumption_net_return(flows, prices, SPEC, 5.0, WEAR)
    assert default.soc_adjust_eur == 0.0
    valued = self_consumption_net_return(flows, prices, SPEC, 5.0, WEAR, 0.5)
    assert valued.soc_adjust_eur < 0.0
    assert valued.realized_eur == pytest.approx(default.realized_eur)


# --- the readings --------------------------------------------------------------


def test_savings_values_by_hand():
    days = [
        _day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0),
        _day("2026-03-02", 2.0, 0.5, -0.25, sc=1.0),
    ]
    coord = _coordinator(days)
    no_battery = realised_savings(coord, SAVINGS_NO_BATTERY_KEY)
    # Import saving plus export gain, gross of wear.
    assert no_battery.kind is Kind.REALISED
    assert no_battery.value == pytest.approx(6.5)
    assert no_battery.period == "2026-03-01/2026-03-02"
    plain = ledger_basis_saving(coord)
    # (3.5 + 2.25) system after wear, minus 3.0 plain self-consumption.
    assert plain.value == pytest.approx(5.75 - 3.0)
    assert plain.basis == "self_consumption"


def test_savings_compare_totals_a_day_that_keeps_more_energy_is_not_negative():
    # System kept 7 kWh more: +2.1 EUR of SoC value on its side, and the
    # baseline total is its cash minus the same value of its drain.
    day = _day("2026-03-01", 3.0, 1.0, -0.5, sc=3.0, soc_adjust=2.1, sc_total=0.9)
    result = ledger_basis_saving(_coordinator([day]))
    assert result.value == pytest.approx((3.5 + 2.1) - 0.9)


def test_legacy_days_without_a_total_are_excluded_and_counted():
    days = [
        _day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0, sc_total=None),
        _day("2026-03-02", 2.0, 0.5, -0.25, sc=1.0, soc_adjust=0.5, sc_total=0.8),
        _day("2026-03-03", 2.0, 0.5, -0.25, sc=1.0, sc_total=None),
    ]
    coord = _coordinator(days)
    result = ledger_basis_saving(coord)
    assert result.value == pytest.approx((2.25 + 0.5) - 0.8)
    attrs = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)
    assert attrs["legacy_baseline_days_excluded"] == 2
    assert attrs["sealed_days"] == 1
    other = SENSOR_BY_KEY[SAVINGS_NO_BATTERY_KEY].attributes_fn(coord)
    assert other["legacy_baseline_days_excluded"] == 0


def test_sealed_dates_and_component_sums_reproduce_the_sensor_value():
    legacy = _day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0, sc_total=None)
    no_total = replace(
        _day("2026-03-02", 2.0, 0.5, -0.25, sc=1.0, soc_adjust=0.5, sc_total=0.8),
        total_eur=None,
    )
    full = _day("2026-03-03", 1.0, 0.5, -0.25, sc=0.5, sc_total=0.5)
    coord = _coordinator([legacy, no_total, full])
    attrs = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)
    assert attrs["sealed_dates"] == ["2026-03-02", "2026-03-03"]
    # realized_eur stands in for the None total: 2.25 + 1.25.
    assert attrs["system_total_sum_eur"] == pytest.approx(2.25 + 1.25)
    assert attrs["baseline_total_sum_eur"] == pytest.approx(1.3)
    value = ledger_basis_saving(coord).value
    assert attrs["system_total_sum_eur"] - attrs["baseline_total_sum_eur"] == (
        pytest.approx(value, abs=1e-9)
    )
    assert attrs["legacy_baseline_days_excluded"] == 1
    other = SENSOR_BY_KEY[SAVINGS_NO_BATTERY_KEY].attributes_fn(coord)
    assert other["baseline_total_sum_eur"] is None
    assert other["sealed_dates"] == ["2026-03-01", "2026-03-02", "2026-03-03"]


def test_sealed_dates_empty_and_sums_none_without_a_ledger():
    coord = SimpleNamespace(ems_shadow=None)
    for key in (SAVINGS_SELF_CONSUMPTION_KEY, SAVINGS_NO_BATTERY_KEY):
        attrs = SENSOR_BY_KEY[key].attributes_fn(coord)
        assert attrs["sealed_dates"] == []
        assert attrs["system_total_sum_eur"] is None
        assert attrs["baseline_total_sum_eur"] is None


def test_self_consumption_counts_only_days_with_a_baseline_on_both_sides():
    days = [
        _day("2026-03-01", 3.0, 1.0, -0.5, sc=None),
        _day("2026-03-02", 2.0, 0.5, -0.25, sc=1.0),
    ]
    plain = ledger_basis_saving(_coordinator(days))
    assert plain.value == pytest.approx((2.0 + 0.5 - 0.25) - 1.0)


@pytest.mark.parametrize("key", [SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY])
def test_output_is_the_same_with_and_without_a_plan(key):
    days = [_day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0)]
    plan = SimpleNamespace(steps=[object()])
    with_plan = realised_savings(_coordinator(days, plan=plan), key)
    without_plan = realised_savings(_coordinator(days, plan=None), key)
    assert with_plan == without_plan
    deleted = _coordinator(days)
    del deleted.lp_plan_view
    del deleted.ems_shadow.last_plan_view
    assert realised_savings(deleted, key) == with_plan


@pytest.mark.parametrize("key", [SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY])
@pytest.mark.parametrize("sealed", [0, 1, 3])
def test_no_history_gives_none_with_a_reason_and_history_gives_a_value(key, sealed):
    days = [_day(f"2026-03-0{i + 1}", 1.0, 0.5, -0.1, sc=0.5) for i in range(sealed)]
    rows = [_row(d.date, 0.5, -0.1) for d in days]
    coord = _coordinator(days, rows=rows)
    result = realised_savings(coord, key)
    sensor = SENSOR_BY_KEY[key]
    attrs = sensor.attributes_fn(coord)
    if sealed == 0:
        assert result.value is None
        assert result.reason == REASON_NO_DAY_DATA
        assert sensor.value_fn(coord) is None
        assert attrs["unavailable_reason"] == REASON_NO_DAY_DATA
        assert attrs["unavailable_reason_text"]
    else:
        assert result.value is not None and result.reason is None
        assert sensor.value_fn(coord) is not None
        assert attrs["unavailable_reason"] is None
        assert attrs["sealed_days"] == sealed
        assert attrs["days"] == sealed
        assert attrs["period"] == result.period
        assert attrs["basis"] == result.basis


def test_sealed_days_without_any_baseline_explain_themselves():
    coord = _coordinator([_day("2026-03-01", 1.0, 0.5, -0.1, sc=None)])
    plain = ledger_basis_saving(coord)
    assert plain.value is None
    assert plain.reason == REASON_NO_SELF_CONSUMPTION_BASELINE
    # The other figure does not depend on the baseline.
    assert realised_savings(coord, SAVINGS_NO_BATTERY_KEY).value is not None
    # The displayed figure reads finance rows: no row, catalogue reason.
    assert unavailable_reason(coord, SAVINGS_SELF_CONSUMPTION_KEY)["code"] == (
        REASON_NO_DAY_DATA
    )


def _self_consumption_reason(days):
    result = ledger_basis_saving(_coordinator(days))
    assert result.value is None
    return result.reason


def test_only_legacy_days_give_legacy_baseline_pending():
    # Legacy: realised cash present, total absent.
    days = [_day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0, sc_total=None)]
    assert _self_consumption_reason(days) == REASON_LEGACY_BASELINE_PENDING


def test_only_undescribed_days_keep_no_self_consumption_baseline():
    # Undescribed: realised and total both absent.
    days = [_day("2026-03-01", 3.0, 1.0, -0.5, sc=None)]
    assert _self_consumption_reason(days) == REASON_NO_SELF_CONSUMPTION_BASELINE


def test_mixed_legacy_and_undescribed_days_give_legacy_baseline_pending():
    days = [
        _day("2026-03-01", 3.0, 1.0, -0.5, sc=None),
        _day("2026-03-02", 3.0, 1.0, -0.5, sc=2.0, sc_total=None),
    ]
    assert _self_consumption_reason(days) == REASON_LEGACY_BASELINE_PENDING


def test_legacy_reason_leaves_the_other_saving_and_the_counter_alone():
    coord = _coordinator([_day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0, sc_total=None)])
    assert realised_savings(coord, SAVINGS_NO_BATTERY_KEY).value is not None
    attrs = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)
    assert attrs["legacy_baseline_days_excluded"] == 1


def test_reason_for_a_missing_soc_source_and_a_missing_ledger():
    assert (
        realised_savings(_coordinator([], no_soc=True), SAVINGS_NO_BATTERY_KEY).reason
        == REASON_NO_SOC_SOURCE
    )
    bare = SimpleNamespace()
    assert realised_savings(bare, SAVINGS_NO_BATTERY_KEY).reason == REASON_NO_LEDGER_YET
    assert SENSOR_BY_KEY[SAVINGS_NO_BATTERY_KEY].value_fn(bare) is None


def test_every_new_reason_has_a_text_and_is_in_the_catalogue():
    assert REASON_NO_SELF_CONSUMPTION_BASELINE in REASON_CODES
    assert UNAVAILABLE_REASONS[REASON_NO_SELF_CONSUMPTION_BASELINE]


def test_incomplete_days_are_published():
    days = [_day("2026-03-01", 1.0, 0.5, -0.1, sc=0.5, complete=False)]
    attrs = SENSOR_BY_KEY[SAVINGS_NO_BATTERY_KEY].attributes_fn(_coordinator(days))
    assert attrs["incomplete_days"] == 1


# --- sealing and persistence -----------------------------------------------------


def test_sealed_day_round_trips_with_and_without_a_baseline():
    day = _day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0)
    assert SealedDay.from_dict(day.to_dict()) == day
    old = _day("2026-03-01", 3.0, 1.0, -0.5, sc=None)
    assert "self_consumption_realized_eur" not in old.to_dict()
    assert SealedDay.from_dict(old.to_dict()).self_consumption_realized_eur is None
    bad = {**day.to_dict(), "self_consumption_realized_eur": float("nan")}
    with pytest.raises(ValueError, match="not finite"):
        SealedDay.from_dict(bad)
    assert day.to_dict()["self_consumption_total_eur"] == 2.0
    assert "self_consumption_total_eur" not in old.to_dict()
    assert SealedDay.from_dict(old.to_dict()).self_consumption_total_eur is None
    bad = {**day.to_dict(), "self_consumption_total_eur": float("inf")}
    with pytest.raises(ValueError, match="not finite"):
        SealedDay.from_dict(bad)


def _feed(accumulator, battery_fn):
    """Two days of synthetic flows, one refresh per quarter, evening discharge."""
    now = datetime(2026, 3, 10, 22, 0, tzinfo=UTC)
    price = (0.30, 0.10)
    accumulator.add(now, _power(0, 0), 5.0, price, TZ, WEAR, None, battery_fn)
    for _ in range(4 * 30):
        now += timedelta(minutes=15)
        accumulator.add(
            now, _power(2000.0, 2000.0), 5.0, price, TZ, WEAR, None, battery_fn
        )
    return now


def _power(load_w, import_w):
    return PowerFlows(
        house_load_w=load_w,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=import_w,
        grid_export_w=0.0,
    )


def test_sealing_stores_the_baseline_when_a_battery_is_known():
    accumulator = NetReturnAccumulator()
    _feed(accumulator, lambda: SPEC)
    sealed = accumulator.sealed_days()
    assert sealed
    assert all(day.self_consumption_realized_eur is not None for day in sealed)
    # The system imported everything (no battery use); plain self-consumption
    # discharged the battery for the load, so it earned more than the system.
    assert all(day.self_consumption_realized_eur > day.realized_eur for day in sealed)
    # The baseline drained the battery, so its total sits below its cash.
    assert all(
        day.self_consumption_total_eur is not None
        and day.self_consumption_total_eur <= day.self_consumption_realized_eur
        for day in sealed
    )


@pytest.mark.parametrize("battery_fn", [None, lambda: None, lambda: 1 / 0])
def test_sealing_without_a_usable_battery_stores_no_baseline(battery_fn):
    accumulator = NetReturnAccumulator()
    _feed(accumulator, battery_fn)
    sealed = accumulator.sealed_days()
    assert sealed
    assert all(day.self_consumption_realized_eur is None for day in sealed)


# --- wear rate per sealed day --------------------------------------------------


def _rated(date, rate, wear=-0.1):
    day = _day(date, 1.0, 0.5, wear, sc=0.5)
    return replace(day, wear_rate_eur_per_dc_kwh=rate)


def test_sum_over_mixed_rates_keeps_sealed_wear_and_shows_both_rates():
    days = [_rated("2026-03-01", 0.053, -1.0), _rated("2026-03-02", 0.021, -0.4)]
    coordinator = _coordinator(days)
    for key in (SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY):
        attrs = SENSOR_BY_KEY[key].attributes_fn(coordinator)
        assert attrs["wear_rate_min_eur_per_dc_kwh"] == 0.021
        assert attrs["wear_rate_max_eur_per_dc_kwh"] == 0.053
    net = SENSOR_BY_KEY["net_return_after_wear"].attributes_fn(coordinator)
    assert net["wear_eur"] == pytest.approx(-1.4)


def test_applied_now_rate_comes_from_the_wear_block_source(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.ems_bridge.resolved_wear_dc",
        # #3196: the provider passes ``apply_raise=WEAR_APPLY_RAISE`` as a
        # keyword, so the stand-in must accept it (a one-argument lambda raised
        # TypeError, which the provider turns into None).
        lambda _c, *_a, **_k: SimpleNamespace(eur_per_dc_kwh=0.0477),
    )
    coordinator = _coordinator([_rated("2026-03-01", 0.0202)])
    for key in (SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY):
        attrs = SENSOR_BY_KEY[key].attributes_fn(coordinator)
        assert attrs["wear_rate_applied_now_eur_per_dc_kwh"] == 0.0477
        assert attrs["wear_rate_min_eur_per_dc_kwh"] == 0.0202


def test_applied_now_rate_equals_wear_cost_applied_rate_unpatched():
    from custom_components.alpha_ems_manager import diagnostics

    coordinator = _coordinator([_rated("2026-03-01", 0.0202)])
    coordinator.config = SimpleNamespace(battery_capacity_kwh=10.0)
    block = diagnostics._wear_cost_block(coordinator)
    expected = block["applied_eur_per_dc_kwh"]
    assert isinstance(expected, float) and expected > 0
    for key in (SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY):
        attrs = SENSOR_BY_KEY[key].attributes_fn(coordinator)
        assert attrs["wear_rate_applied_now_eur_per_dc_kwh"] == expected


def test_unknown_rates_are_none_not_zero():
    days = [_day("2026-03-01", 1.0, 0.5, -0.1, sc=0.5)]
    coordinator = _coordinator(days)
    for key in (SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY):
        attrs = SENSOR_BY_KEY[key].attributes_fn(coordinator)
        assert attrs["wear_rate_min_eur_per_dc_kwh"] is None
        assert attrs["wear_rate_max_eur_per_dc_kwh"] is None
    assert sealed_wear_rate_range([]) == (None, None)
    mixed = [days[0], _rated("2026-03-02", 0.03)]
    assert sealed_wear_rate_range(mixed) == (0.03, 0.03)


def test_net_return_after_wear_attributes_show_the_rate_range():
    days = [_rated("2026-03-01", 0.053), _rated("2026-03-02", 0.021)]
    attrs = SENSOR_BY_KEY["net_return_after_wear"].attributes_fn(_coordinator(days))
    assert attrs["wear_rate_min_eur_per_dc_kwh"] == 0.021
    assert attrs["wear_rate_max_eur_per_dc_kwh"] == 0.053
    old = SENSOR_BY_KEY["net_return_after_wear"].attributes_fn(
        _coordinator([_day("2026-03-01", 1.0, 0.5, -0.1, sc=0.5)])
    )
    assert old["wear_rate_min_eur_per_dc_kwh"] is None


def test_net_return_after_wear_names_the_baseline_and_keeps_the_basis():
    days = [_rated("2026-03-01", 0.053), _rated("2026-03-02", 0.021)]
    sensor = SENSOR_BY_KEY["net_return_after_wear"]
    attrs = sensor.attributes_fn(_coordinator(days))
    assert attrs["basis"] == "import_saving + export_gain + wear"
    assert attrs["baseline"] == "house_without_battery"
    assert "no stored-energy value" in attrs["basis_note"]


def test_savings_sensors_expose_baseline_level_wear_and_stored_value():
    days = [_day("2026-03-01", 1.0, 0.5, -0.1, sc=0.5)]
    coordinator = _coordinator(days, rows=[_row("2026-03-01", 0.5, -0.1)])
    no_bat = SENSOR_BY_KEY[SAVINGS_NO_BATTERY_KEY].attributes_fn(coordinator)
    own = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coordinator)
    assert (no_bat["baseline"], no_bat["level"]) == ("no_battery", "realised_cash")
    assert no_bat["wear_included"] is False
    assert no_bat["stored_value_included"] is False
    assert own["baseline"] == "plain_self_consumption"
    assert own["level"] == "realised_incl_stored_value"
    assert own["wear_included"] is True and own["stored_value_included"] is True
    assert no_bat["baseline"] != own["baseline"]
    for attrs in (no_bat, own):
        assert attrs["days"] == attrs["sealed_days"] == 1
        assert attrs["window"] == attrs["period"]


def test_self_consumption_figure_and_last_7_days_differ_through_days_not_baseline():
    """Issue #4214: same baseline, different days covered (synthetic fixture).

    Ledger: 10 sealed days 03-01..03-10, the first three without a baseline
    total (legacy). Finance rows: the same dates, but 03-08 has no row.
    """
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FinanceDay,
    )
    from custom_components.alpha_ems_manager.ems.insight.return_levels import (
        return_levels,
    )

    dates = [f"2026-03-{n:02d}" for n in range(1, 11)]
    ledger = [
        _day(d, 2.0, 0.5, -0.25, sc=1.0, sc_total=None if i < 3 else 1.0)
        for i, d in enumerate(dates)
    ]
    coord = _coordinator(ledger)
    attrs = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)
    assert attrs["sealed_days"] == 7
    assert attrs["legacy_baseline_days_excluded"] == 3
    # Each kept day: (2.0 + 0.5 - 0.25) system minus 1.0 plain = 1.25.
    value = ledger_basis_saving(coord).value
    assert value == pytest.approx(7 * 1.25)
    assert attrs["ledger_basis_window"] == "2026-03-04/2026-03-10"
    assert attrs["ledger_basis_saving_eur"] == pytest.approx(value)

    rows = [
        FinanceDay(
            date=d,
            actual_net_cost_eur=-2.25,
            cash_saving_eur=2.5,
            plain_self_consumption_cost_eur=-1.0,
        )
        for d in dates
        if d != "2026-03-08"
    ]
    scope = return_levels(rows)["last_7_days"]
    # 7 calendar dates 03-04..03-10; the date without a row is a gap.
    assert scope["window"] == "2026-03-04/2026-03-10"
    assert scope["days"] == 6
    assert scope["saving_days_excluded"] == []
    assert scope["saving_vs_plain_self_consumption_eur"] == pytest.approx(6 * 1.25)
    # Same window text, same per-day saving, different days: the totals differ.
    assert value != pytest.approx(scope["saving_vs_plain_self_consumption_eur"])


# --- the displayed figure reads the stored finance-day rows (#5190) ----------


def test_sensor_sums_finance_rows_and_names_its_dates():
    rows = [
        _row("2026-03-01", -1.0, -2.25),
        _row("2026-03-02", -0.5, -0.25),
        _row("2026-03-03", None, -1.0),
        _row("2026-03-04", -1.0, None),
    ]
    # Ledger holds other days (ledger-only 03-10, as the 20-12 pattern).
    ledger = [
        _day("2026-03-02", 2.0, 0.5, -0.25, sc=1.0),
        _day("2026-03-10", 1, 0, 0, sc=0.5),
    ]
    coord = _coordinator(ledger, rows=rows)
    result = realised_savings(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    # AC-1: sum of plain - actual over the dates.
    assert result.value == pytest.approx((-1.0 + 2.25) + (-0.5 + 0.25))
    assert result.period == "2026-03-01/2026-03-02"
    assert result.basis == "self_consumption"
    attrs = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)
    assert attrs["dates"] == ["2026-03-01", "2026-03-02"]
    assert attrs["days"] == 2
    assert attrs["window"] == "2026-03-01/2026-03-02"
    # AC-3: rows lacking a value are listed with a reason and not summed.
    assert attrs["excluded_dates"] == [
        {"date": "2026-03-03", "reason": "plain_self_consumption_cost_eur missing"},
        {"date": "2026-03-04", "reason": "actual_net_cost_eur missing"},
    ]
    # AC-4: ledger figure and ledger meaning of sealed_* stay.
    assert attrs["ledger_basis_saving_eur"] == pytest.approx(2.25 - 1.0 + 1.0 - 0.5)
    assert attrs["ledger_basis_window"] == "2026-03-02/2026-03-10"
    assert attrs["sealed_dates"] == ["2026-03-02", "2026-03-10"]
    assert attrs["sealed_days"] == 2
    assert "plain_self_consumption_cost_eur" in attrs["definition"]


def test_sensor_equals_return_levels_over_the_same_dates():
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        FinanceDay,
    )
    from custom_components.alpha_ems_manager.ems.insight.return_levels import (
        return_levels,
    )

    raw = [_row(f"2026-03-{n:02d}", -1.0 - n / 10, -2.0 - n / 7) for n in range(1, 6)]
    coord = _coordinator([], rows=raw)
    value = realised_savings(coord, SAVINGS_SELF_CONSUMPTION_KEY).value
    dates = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)["dates"]
    days = [
        FinanceDay(
            date=r["date"],
            plain_self_consumption_cost_eur=r["plain_self_consumption_cost_eur"],
            actual_net_cost_eur=r["actual_net_cost_eur"],
            cash_saving_eur=0.0,
        )
        for r in raw
        if r["date"] in dates
    ]
    scope = return_levels(days)["month"]
    assert value == pytest.approx(
        scope["saving_vs_plain_self_consumption_eur"], abs=0.01
    )


@pytest.mark.parametrize(
    "rows",
    [None, [], [_row("2026-03-01", None, -1.0)]],
    ids=["no-store", "empty", "none"],
)
def test_no_qualifying_finance_row_gives_a_reason_never_zero(rows):
    coord = _coordinator([_day("2026-03-01", 1.0, 0.5, -0.1, sc=0.5)], rows=rows)
    result = realised_savings(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    assert result.value is None
    assert result.reason == REASON_NO_DAY_DATA
    attrs = SENSOR_BY_KEY[SAVINGS_SELF_CONSUMPTION_KEY].attributes_fn(coord)
    assert attrs["dates"] == [] and attrs["days"] == 0
    # The old ledger figure stays available.
    assert attrs["ledger_basis_saving_eur"] is not None


def test_unreadable_store_gives_no_value():
    class Broken:
        def rows(self):
            raise RuntimeError("boom")

    coord = _coordinator([])
    coord.finance_day_store = Broken()
    result = realised_savings(coord, SAVINGS_SELF_CONSUMPTION_KEY)
    assert result.value is None and result.reason == REASON_NO_DAY_DATA


def test_no_battery_saving_ignores_finance_rows():
    days = [_day("2026-03-01", 3.0, 1.0, -0.5, sc=2.0)]
    with_rows = _coordinator(days, rows=[_row("2026-03-09", -1.0, -2.0)])
    without = _coordinator(days)
    assert realised_savings(with_rows, SAVINGS_NO_BATTERY_KEY) == realised_savings(
        without, SAVINGS_NO_BATTERY_KEY
    )
