"""The accumulator knows when a first day is in progress (synthetic data)."""

from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator


def test_fresh_accumulator_has_no_started_day():
    assert NetReturnAccumulator().first_day_in_progress is False


def test_started_day_without_a_sealed_day_is_in_progress():
    acc = NetReturnAccumulator()
    acc._day = "2030-01-10"
    assert acc.first_day_in_progress is True
    acc._sealed_days = [object()]
    assert acc.first_day_in_progress is False


# --- reason choice once learned history exists (#2151) ---------------------

from datetime import date  # noqa: E402

from custom_components.alpha_ems_manager import sensor_provider  # noqa: E402
from custom_components.alpha_ems_manager.coordinator import (  # noqa: E402
    AlphaEmsCoordinator,
)
from custom_components.alpha_ems_manager.data_provider.reasons import (  # noqa: E402
    REASON_FIRST_DAY_IN_PROGRESS,
    REASON_NO_DAY_DATA,
)
from tests.test_storage_reader import _coord_for, _record  # noqa: E402

NO_HISTORY = "no_finalised_days"
FINAL = {"at": "2027-01-02T00:00:00+00:00", "bv": "b1", "v": 0.5}


def _fake(records, *, started=True):
    base = _coord_for(records)
    acc = NetReturnAccumulator()
    if started:
        acc._day = "2030-01-10"
    base.ems_shadow = SimpleNamespace(net_return=acc)
    base.insight = SimpleNamespace(net_today=None)
    base.entry = SimpleNamespace(options={})
    return base


def _with_final():
    record = _record(date(2030, 1, 9))
    record.final_benefit = dict(FINAL)
    return record


def _lp_reason(coord):
    return AlphaEmsCoordinator._lp_empty_reason(coord, False)


def test_fresh_install_still_reports_first_day_everywhere():
    coord = _fake([_record(date(2030, 1, 9))])  # record without a final benefit
    coord.ems_shadow.net_return.snapshot_fields = lambda: {"net_today": object()}
    assert not sensor_provider.learned_history_exists(coord)
    assert _lp_reason(coord) == REASON_FIRST_DAY_IN_PROGRESS
    assert sensor_provider._no_sealed_day_reason(coord) == (
        REASON_FIRST_DAY_IN_PROGRESS
    )
    for key in sensor_provider.NET_RETURN_KEYS:
        assert sensor_provider._ledger_reason(coord, key) == (
            REASON_FIRST_DAY_IN_PROGRESS
        )


def test_learned_history_replaces_first_day_on_the_lp_path():
    coord = _fake([_with_final()])
    assert sensor_provider.learned_history_exists(coord)
    assert _lp_reason(coord) == "sealing_pending"
    assert AlphaEmsCoordinator._lp_empty_reason(coord, True) == (
        "no_finalised_days_in_accounting_period"
    )


def test_lp_reason_keeps_no_history_when_a_day_is_already_sealed():
    coord = _fake([_with_final()])
    coord.ems_shadow.net_return._sealed_days = [object()]
    assert _lp_reason(coord) == NO_HISTORY


def test_no_learned_history_and_no_started_day_keeps_no_history_on_lp_path():
    coord = _fake([_record(date(2030, 1, 9))], started=False)
    assert _lp_reason(coord) == NO_HISTORY


def test_learned_history_replaces_first_day_on_the_measured_path():
    coord = _fake([_with_final()])
    coord.ems_shadow.net_return.snapshot_fields = lambda: {"net_today": object()}
    assert sensor_provider._no_sealed_day_reason(coord) == "sealing_pending"
    for key in sensor_provider.NET_RETURN_KEYS:
        assert sensor_provider._ledger_reason(coord, key) == "sealing_pending"


def test_without_history_the_net_return_keys_keep_no_day_data():
    coord = _fake([_record(date(2030, 1, 9))], started=False)
    for key in sensor_provider.NET_RETURN_KEYS:
        assert sensor_provider._ledger_reason(coord, key) == REASON_NO_DAY_DATA


def test_a_sealed_day_removes_sealing_pending_on_the_measured_path():
    coord = _fake([_with_final()])
    coord.ems_shadow.net_return._sealed_days = [object()]
    for key in sensor_provider.NET_RETURN_KEYS:
        assert sensor_provider._ledger_reason(coord, key) == REASON_NO_DAY_DATA


def test_learned_history_exists_is_false_when_the_store_read_raises():
    assert sensor_provider.learned_history_exists(SimpleNamespace()) is False


# --- restore keeps every valid sealed day and reports its outcome -----------

from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

import pytest  # noqa: E402

from custom_components.alpha_ems_manager import ems_runner  # noqa: E402
from custom_components.alpha_ems_manager.net_return import SealedDay  # noqa: E402
from custom_components.alpha_ems_manager.normalization import PowerFlows  # noqa: E402

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 20, 12, 0, tzinfo=TZ)
INFO_KEYS = {
    "document_loaded",
    "sealed_days_restored",
    "sealed_days_skipped",
    "day",
    "reason",
}


def _sealed(day):
    return SealedDay(day, 0.5, 0.25, -0.0625, 0.125, 0.8125, 96, 0.0, True).to_dict()


def _doc(**over):
    doc = {
        "version": 1,
        "month": "2027-01",
        "flows": [],
        "prices": [],
        "soc_start": 2.0,
        "last_at": None,
        "day": "2027-01-20",
        "sealed_days": [_sealed("2027-01-18"), _sealed("2027-01-19")],
    }
    doc.update(over)
    return doc


def _flows():
    return PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )


def test_restart_keeps_sealed_days_after_two_date_changes():
    acc = NetReturnAccumulator()
    start = datetime(2027, 1, 5, 23, 0, tzinfo=TZ)
    for i in range(16):
        acc.add(start + timedelta(minutes=15 * i), _flows(), 5.0, (0.3, 0.1), TZ, 0.0)
        # two local date changes are crossed within these steps
    start2 = datetime(2027, 1, 6, 23, 0, tzinfo=TZ)
    for i in range(16):
        acc.add(start2 + timedelta(minutes=15 * i), _flows(), 5.0, (0.3, 0.1), TZ, 0.0)
    assert len(acc.sealed_days()) >= 2
    fresh = NetReturnAccumulator()
    assert fresh.restore(
        acc.to_dict(start2 + timedelta(hours=4), TZ), start2 + timedelta(hours=4), TZ
    )
    assert fresh.sealed_days() == acc.sealed_days()
    assert fresh.first_day_in_progress is False
    assert fresh.restore_info["sealed_days_restored"] == len(acc.sealed_days())


def test_one_invalid_record_skips_only_that_record():
    docs = _doc(
        sealed_days=[_sealed("2027-01-18"), {"date": "bad"}, _sealed("2027-01-19")]
    )
    acc = NetReturnAccumulator()
    assert acc.restore(docs, NOW, TZ) is True
    assert [d.date for d in acc.sealed_days()] == ["2027-01-18", "2027-01-19"]
    assert acc.restore_info["sealed_days_skipped"] == 1
    assert acc.restore_info["sealed_days_restored"] == 2
    assert acc.restore_info["reason"] is None
    assert acc.restore_info["day"] == "2027-01-20"
    assert acc.first_day_in_progress is False


def test_corrupt_flows_keep_sealed_days_and_report_flows_invalid():
    acc = NetReturnAccumulator()
    assert acc.restore(_doc(flows=[{"bad": 1}], prices=[[0.1, 0.1]]), NOW, TZ) is False
    assert len(acc.sealed_days()) == 2
    assert acc.restore_info["reason"] == "flows_invalid"
    assert acc.restore_info["sealed_days_restored"] == 2


def test_other_month_keeps_sealed_days_and_reports_other_month():
    acc = NetReturnAccumulator()
    assert acc.restore(_doc(month="2026-12"), NOW, TZ) is False
    assert len(acc.sealed_days()) == 2
    assert acc.restore_info["reason"] == "other_month"


def test_no_document_and_unknown_version_reasons():
    acc = NetReturnAccumulator()
    assert acc.restore(None, NOW, TZ) is False
    assert acc.restore_info["reason"] == "no_document"
    assert acc.restore_info["document_loaded"] is False
    acc = NetReturnAccumulator()
    assert acc.restore(_doc(version=2), NOW, TZ) is False
    assert acc.restore_info["reason"] == "unknown_version"
    assert acc.restore_info["document_loaded"] is True
    assert acc.sealed_days() == ()


def _diag(runner):
    runner.last_outcome = ems_runner.PlannerOutcome(None, "ok", 1.0, "quarter")
    return runner.diagnostics()


def test_diagnostics_net_return_restore_key_is_separate_and_scalar():
    runner = ems_runner.ShadowRunner()
    diag = _diag(runner)
    assert "net_return_restore" in diag and diag["net_return_restore"] is None
    assert diag["restart_gate"] is None
    runner.net_return.restore(
        _doc(sealed_days=[{"x": 1}, _sealed("2027-01-19")]), NOW, TZ
    )
    block = _diag(runner)["net_return_restore"]
    assert set(block) == INFO_KEYS
    assert all(isinstance(v, (bool, int, str, type(None))) for v in block.values())
    assert block["sealed_days_skipped"] == 1
    assert _diag(runner)["restart_gate"] is None


def test_diagnostics_key_is_none_without_an_accumulator():
    runner = ems_runner.ShadowRunner()
    runner.net_return = SimpleNamespace()
    assert _diag(runner)["net_return_restore"] is None


# --- a skipped day is retried; the last attempt is exposed -------------------


def _seal(acc, now):
    acc._seal_finished_days(now, TZ, 0.0, (0.3, 0.1))


def _acc_with_a_finished_day():
    acc = NetReturnAccumulator()
    start = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    for i in range(8):
        acc.add(start + timedelta(minutes=15 * i), _flows(), 5.0, (0.3, 0.1), TZ, 0.0)
    return acc


def test_skipped_day_is_retried_and_sealed_once_the_soc_start_exists():
    acc = _acc_with_a_finished_day()
    soc = acc._soc_start
    acc._soc_start = None
    tomorrow = datetime(2027, 1, 6, 0, 5, tzinfo=TZ)
    _seal(acc, tomorrow)
    assert acc._day != "2027-01-06" and acc.sealed_days() == ()
    assert acc.last_seal() == {
        "date": "2027-01-06",
        "outcome": "skipped",
        "reason": "soc_start_missing",
        "sealed_count": 0,
    }
    assert acc.first_day_in_progress is True
    acc._soc_start = soc
    _seal(acc, tomorrow + timedelta(minutes=15))
    assert [d.date for d in acc.sealed_days()] == ["2027-01-05"]
    assert acc.last_seal()["outcome"] == "sealed"
    assert acc.last_seal()["sealed_count"] == 1


def test_skipped_day_without_flows_reports_no_flows():
    acc = NetReturnAccumulator()
    acc._soc_start = 2.0
    _seal(acc, datetime(2027, 1, 6, 0, 5, tzinfo=TZ))
    assert acc.last_seal()["reason"] == "no_flows"
    assert acc._day is None


def test_handled_day_is_not_processed_again_in_the_same_local_day():
    acc = _acc_with_a_finished_day()
    tomorrow = datetime(2027, 1, 6, 0, 5, tzinfo=TZ)
    _seal(acc, tomorrow)
    assert acc.last_seal()["outcome"] == "sealed"
    acc._last_seal = None
    acc._soc_start = None  # would be a skip if the day were processed again
    _seal(acc, tomorrow + timedelta(hours=3))
    assert acc.last_seal() is None
    # the next local day with nothing new to seal records that outcome
    acc._soc_start = 2.0
    _seal(acc, datetime(2027, 1, 7, 0, 5, tzinfo=TZ))
    assert acc.last_seal()["outcome"] == "nothing_to_seal"
    assert acc._day == "2027-01-07"


def test_diagnostics_publish_the_last_seal_attempt():
    runner = ems_runner.ShadowRunner()
    assert _diag(runner)["net_return_last_seal"] is None
    runner.net_return._soc_start = 2.0
    _seal(runner.net_return, datetime(2027, 1, 6, 0, 5, tzinfo=TZ))
    assert _diag(runner)["net_return_last_seal"] == {
        "date": "2027-01-06",
        "outcome": "skipped",
        "reason": "no_flows",
        "sealed_count": 0,
    }
    runner.net_return = SimpleNamespace()
    assert _diag(runner)["net_return_last_seal"] is None


def test_sealed_days_survive_a_save_and_reload():
    acc = _acc_with_a_finished_day()
    _seal(acc, datetime(2027, 1, 6, 0, 5, tzinfo=TZ))
    assert acc.sealed_days()
    now = datetime(2027, 1, 6, 9, 0, tzinfo=TZ)
    fresh = NetReturnAccumulator()
    assert fresh.restore(acc.to_dict(now, TZ), now, TZ)
    assert fresh.sealed_days() == acc.sealed_days()
    assert fresh._day == acc._day == "2027-01-06"
    _seal(fresh, now)  # the restored day counts as handled
    assert fresh.last_seal() is None


def test_sealed_day_carries_the_p1_basis_and_survives_a_reload():
    acc = _acc_with_a_finished_day()
    _seal(acc, datetime(2027, 1, 6, 0, 5, tzinfo=TZ))
    (day,) = acc.sealed_days()
    assert day.baseline_meter_basis == "p1"
    assert day.to_dict()["baseline_meter_basis"] == "p1"
    now = datetime(2027, 1, 6, 9, 0, tzinfo=TZ)
    fresh = NetReturnAccumulator()
    assert fresh.restore(acc.to_dict(now, TZ), now, TZ)
    assert fresh.sealed_days()[0].baseline_meter_basis == "p1"


def test_stored_sealed_day_without_the_basis_key_decodes_as_none():
    stored = _sealed("2027-01-18")
    assert "baseline_meter_basis" not in stored
    assert SealedDay.from_dict(stored).baseline_meter_basis is None
    with pytest.raises(ValueError, match="baseline meter basis"):
        SealedDay.from_dict({**stored, "baseline_meter_basis": 1})


def test_runtime_store_diagnostics_report_loaded_and_trend_samples():
    from custom_components.alpha_ems_manager import diagnostics
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )
    from custom_components.alpha_ems_manager.ems.forecast.score import (
        ForecastScore,
    )

    trend = ErrorTrend()
    trend.record(
        "load", "champ", date(2027, 1, 5), ForecastScore(0.2, 5.0, 0, 0, 0, 1.0, 7)
    )
    coord = SimpleNamespace(
        runtime_store=SimpleNamespace(loaded=True, read_only=False),
        forecast_error_trend=trend,
    )
    assert diagnostics.runtime_store_diagnostics(coord) == {
        "loaded": True,
        "read_only": False,
        "load_error_trend_samples": 7,
        "load_scored_quarters_today": 0,
        "load_scored_day": None,
        "load_min_scored_quarters": 20,
        "evidence": dict.fromkeys(
            (
                "partitions",
                "read_only_partitions",
                "sections",
                "refused",
                "sections_written",
                "evaluation_days",
                "regret_days",
                "findings_quarter",
                "findings_day",
                "quarters_recorded",
                "quarters_filled",
            ),
            "not computed: evidence store not available",
        ),
        "plan_inputs": {"reason": "not computed: plan inputs not available"},
        # #4365: forecast archive block, degraded without an evidence store
        "forecast_archive": {"reason": "not computed: evidence store not available"},
    }
    empty = diagnostics.runtime_store_diagnostics(SimpleNamespace())
    assert empty["loaded"] is None and empty["load_error_trend_samples"] == 0


def _score_day(day: str, n: int) -> dict:
    return {
        "day": day,
        "actual": [1.0] * n,
        "champion": [1.0] * n,
        "challenger": [1.0] * n,
    }


def test_runtime_store_diagnostics_scored_quarters_take_the_larger_accumulator():
    from custom_components.alpha_ems_manager import diagnostics

    coord = SimpleNamespace(
        ems_learned=SimpleNamespace(
            extra={
                "load_score_day": _score_day("2027-01-05", 7),
                "load_trend_day": _score_day("2027-01-06", 25),
            }
        )
    )
    out = diagnostics.runtime_store_diagnostics(coord)
    assert out["load_scored_quarters_today"] == 25
    assert out["load_scored_day"] == "2027-01-06"
    assert out["load_min_scored_quarters"] == 20


def test_runtime_store_diagnostics_scored_quarters_ignore_bad_input():
    from custom_components.alpha_ems_manager import diagnostics

    nan = float("nan")
    for learned in (
        None,
        SimpleNamespace(),
        SimpleNamespace(extra=None),
        SimpleNamespace(extra={"load_score_day": "junk", "load_trend_day": {}}),
        SimpleNamespace(
            extra={
                "load_score_day": {
                    "day": "2027-01-05",
                    "actual": [nan],
                    "champion": [1.0],
                    "challenger": [1.0],
                }
            }
        ),
    ):
        coord = SimpleNamespace(ems_learned=learned)
        out = diagnostics.runtime_store_diagnostics(coord)
        assert out["load_scored_quarters_today"] == 0
        assert out["load_scored_day"] is None


# --- sealed days keep the throughput of the finished day ---------------------


def _fresh_sealed(acc):
    _seal(acc, datetime(2027, 1, 6, 0, 5, tzinfo=TZ))
    return acc.sealed_days()[0]


def test_new_sealed_day_carries_throughput_including_gap_quarters():
    acc = _acc_with_a_finished_day()
    base = _fresh_sealed(_acc_with_a_finished_day())
    acc._gap_tally["2027-01-05"] = {
        "throughput_dc_kwh": 1.5,
        "discharge_dc_kwh": 0.5,
        "estimated_quarters": 3.0,
    }
    day = _fresh_sealed(acc)
    assert base.throughput_dc_kwh is not None and base.estimated_quarters == 0
    assert day.throughput_dc_kwh == pytest.approx(base.throughput_dc_kwh + 1.5)
    assert day.estimated_quarters == 3


def test_throughput_fields_round_trip_and_version_stays_one():
    acc = _acc_with_a_finished_day()
    acc._gap_tally["2027-01-05"] = {
        "throughput_dc_kwh": 2.0,
        "discharge_dc_kwh": 1.0,
        "estimated_quarters": 2.0,
    }
    day = _fresh_sealed(acc)
    assert SealedDay.from_dict(day.to_dict()) == day
    doc = acc.to_dict(datetime(2027, 1, 6, 0, 5, tzinfo=TZ), TZ)
    assert doc["version"] == 1
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, datetime(2027, 1, 6, 0, 5, tzinfo=TZ), TZ)
    assert fresh.sealed_days() == acc.sealed_days()


def test_legacy_sealed_document_without_the_fields_keeps_none():
    legacy = _sealed("2027-01-18")
    assert "throughput_dc_kwh" not in legacy
    assert "estimated_quarters" not in legacy
    day = SealedDay.from_dict(legacy)
    assert day.throughput_dc_kwh is None and day.estimated_quarters is None
    assert day.to_dict() == legacy


@pytest.mark.parametrize(
    ("bad", "text"),
    [
        ({"throughput_dc_kwh": -1.0}, "throughput"),
        ({"estimated_quarters": -1}, "estimated quarters"),
    ],
)
def test_invalid_throughput_fields_are_rejected(bad, text):
    with pytest.raises(ValueError, match=text):
        SealedDay.from_dict({**_sealed("2027-01-18"), **bad})


def test_sealed_day_is_not_modified_when_sealing_runs_again():
    acc = _acc_with_a_finished_day()
    first = _fresh_sealed(acc)
    acc._gap_tally["2027-01-05"] = {
        "throughput_dc_kwh": 9.0,
        "discharge_dc_kwh": 4.0,
        "estimated_quarters": 5.0,
    }
    acc._day = None
    _seal(acc, datetime(2027, 1, 7, 0, 5, tzinfo=TZ))
    assert acc.sealed_days()[0] == first


def test_euro_values_do_not_depend_on_the_throughput_fields():
    acc = _acc_with_a_finished_day()
    day = _fresh_sealed(acc)
    plain = SealedDay.from_dict(
        {
            k: v
            for k, v in day.to_dict().items()
            if k not in ("throughput_dc_kwh", "estimated_quarters")
        }
    )
    assert plain.total_eur == day.total_eur and plain.wear_eur == day.wear_eur


# --- the wear counter books the shared resolver value on the DC discharge ----


def _wear_run(wear):
    """Day with 10 kWh DC charged and 8 kWh DC discharged, then the next day."""
    acc = NetReturnAccumulator()
    start = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
    steps = [(40_000.0, 0.0), (0.0, 32_000.0), (0.0, 0.0)]
    flows = [
        PowerFlows(
            house_load_w=0.0,
            pv_w=0.0,
            battery_charge_w=chg,
            battery_discharge_w=dis,
            grid_import_w=0.0,
            grid_export_w=0.0,
        )
        for chg, dis in steps
    ]
    acc.add(start, flows[2], 5.0, (0.3, 0.1), TZ, wear)
    totals = None
    for i, f in enumerate(flows, start=1):
        totals = acc.add(
            start + timedelta(minutes=15 * i), f, 5.0, (0.3, 0.1), TZ, wear
        )
    return acc, totals


def test_counter_books_the_resolver_value_on_the_dc_discharge_only():
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        resolve_wear_dc,
    )

    options = {
        "battery_investment_eur": 10000.0,
        "battery_subsidy_eur": 0.0,
        "battery_warranty_cycles": 3110,
        "battery_residual_value_percent": 40,
    }
    resolved = resolve_wear_dc(options, 20.0, "system", 1.0, 1.0)
    assert resolved.source == "derived"
    value = resolved.eur_per_dc_kwh
    assert value == pytest.approx(6000.0 / (3110 * 20.0))
    _, zero = _wear_run(0.0)
    _, booked = _wear_run(value)
    discharge = 8.0
    # the daily figure drops by exactly value x discharge (not x 18 kWh)
    assert booked[0] - zero[0] == pytest.approx(-value * discharge)
    acc, _ = _wear_run(value)
    acc._seal_finished_days(
        datetime(2027, 1, 6, 0, 5, tzinfo=TZ), TZ, value, (0.3, 0.1)
    )
    assert acc.sealed_days()[0].wear_eur == pytest.approx(-value * discharge)


# --- a partial first ledger day is not sealed complete (#5114) -------------

from datetime import UTC  # noqa: E402

_FD_FLOWS = PowerFlows(
    house_load_w=1000.0,
    pv_w=0.0,
    grid_import_w=500.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=500.0,
)
_FD_PRICE = (0.30, 0.10)


def _first_day_sealed(start_h, start_m=0):
    """Refresh every 15 min from the given local time (UTC) to the next day."""
    acc = NetReturnAccumulator()
    t = datetime(2030, 1, 10, start_h, start_m, tzinfo=UTC)
    end = datetime(2030, 1, 11, 0, 0, tzinfo=UTC)
    prices = {}
    q = t
    while q < end:
        prices[q] = _FD_PRICE
        q += timedelta(minutes=15)
    soc = 8.0
    while t <= end:
        acc.add(t, _FD_FLOWS, soc, _FD_PRICE, UTC, 0.1, prices)
        soc -= 0.01
        t += timedelta(minutes=15)
    acc.add(end + timedelta(minutes=15), _FD_FLOWS, soc, _FD_PRICE, UTC, 0.1, {})
    return {d.date: d for d in acc.sealed_days()}


def test_first_day_started_mid_day_is_not_complete():
    day = _first_day_sealed(14)["2030-01-10"]
    assert day.complete is False
    assert day.incomplete_minutes == 14 * 60
    assert day.incomplete_reasons == {"before_first_refresh": 14 * 60}
    assert sensor_provider.day_counts_for_payback(day) is False


def test_first_day_started_at_midnight_is_complete():
    day = _first_day_sealed(0)["2030-01-10"]
    assert day.complete is True
    assert day.incomplete_minutes == 0
    assert sensor_provider.day_counts_for_payback(day) is True
