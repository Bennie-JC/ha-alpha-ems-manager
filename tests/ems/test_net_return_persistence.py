"""Incomplete minutes of the net-return accumulator survive a restart."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    aggregate,
    net_return,
)
from custom_components.alpha_ems_manager.ems_runner import (
    SEALED_DAYS_KEPT,
    NetReturnAccumulator,
    SealedDay,
)

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 3, 10, 9, 0, tzinfo=TZ)


@pytest.fixture(autouse=True)
def _installs_running_since_midnight(monkeypatch):
    """These tests start mid-day on purpose; the unseen start of the first day
    (``before_first_refresh``, #5114) is covered in test_net_return_first_day."""
    original = NetReturnAccumulator.add

    def add(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        self._before_first.clear()
        return result

    monkeypatch.setattr(NetReturnAccumulator, "add", add)


OK = SimpleNamespace(
    house_load_w=1000.0,
    pv_w=0.0,
    grid_import_w=1000.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=0.0,
)


def _with_gap() -> tuple[NetReturnAccumulator, datetime]:
    acc = NetReturnAccumulator()
    acc.add(NOW, OK, 5.0, (0.3, 0.1), TZ, 0.0)
    later = NOW + timedelta(minutes=40)  # beyond the integration gap
    acc.add(later, OK, 5.0, (0.3, 0.1), TZ, 0.0)
    return acc, later


def test_incomplete_minutes_survive_a_restart() -> None:
    acc, later = _with_gap()
    doc = json.loads(json.dumps(acc.to_dict(later, TZ)))
    assert doc["incomplete_minutes"] == {"2027-03-10": 40.0}
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh.incomplete_minutes(later, TZ) == (40.0, 40.0)


def test_document_without_incomplete_minutes_still_restores() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    del doc["incomplete_minutes"]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh.incomplete_minutes(later, TZ) == (0.0, 0.0)


def test_corrupt_incomplete_minutes_start_empty() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    doc["incomplete_minutes"] = {"2027-03-10": "x"}
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is False
    assert fresh.incomplete_minutes(later, TZ) == (0.0, 0.0)


def test_restored_accumulator_keeps_the_day_value_within_the_day() -> None:
    """Restart case: the day value does not fall below its pre-restart value."""
    pv = SimpleNamespace(**{**OK.__dict__, "pv_w": 1000.0, "grid_import_w": 0.0})
    acc = NetReturnAccumulator()
    for minutes in (0, 10, 20):
        before, _ = acc.add(
            NOW + timedelta(minutes=minutes), pv, 5.0, (0.3, 0.1), TZ, 0.0
        )
    at = NOW + timedelta(minutes=20)
    doc = json.loads(json.dumps(acc.to_dict(at, TZ)))
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, at, TZ) is True
    after, _ = fresh.add(at + timedelta(minutes=10), pv, 5.0, (0.3, 0.1), TZ, 0.0)
    assert before is not None and after is not None
    assert after >= before


PRICE = (0.3, 0.1)
WEAR = 0.02
BUSY = SimpleNamespace(
    house_load_w=1000.0,
    pv_w=400.0,
    grid_import_w=300.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=300.0,
)


def _drive(acc: NetReturnAccumulator, start: datetime, count: int) -> datetime:
    """``count`` refreshes, 10 minutes apart from ``start``; returns the last."""
    at = start
    for i in range(count):
        at = start + timedelta(minutes=10 * i)
        acc.add(at, BUSY, 5.0, PRICE, TZ, WEAR)
    return at


def _day_total(acc: NetReturnAccumulator, day: str) -> float:
    days = aggregate(acc._flows, acc._prices, WEAR, acc._soc_start, 0.1, TZ, "day")
    return days[day].net.total_eur


def _cross(acc: NetReturnAccumulator, at: datetime, day: str, monkeypatch) -> float:
    """Add the refresh at ``at``; return the day's aggregate total at that moment.

    The total is taken just before the old months are dropped, i.e. from the
    same flows the sealing sees (the crossing refresh adds the day's last flow).
    """
    seen: list[float] = []
    original = acc._drop_old_months

    def spy(now: datetime, tz) -> None:
        seen.append(_day_total(acc, day))
        original(now, tz)

    monkeypatch.setattr(acc, "_drop_old_months", spy)
    acc.add(at, BUSY, 5.0, PRICE, TZ, WEAR)
    return seen[0]


def test_midnight_seals_the_previous_day_once(monkeypatch) -> None:
    acc = NetReturnAccumulator()
    last = _drive(acc, datetime(2027, 3, 10, 22, 0, tzinfo=TZ), 12)  # to 23:50
    assert acc.sealed_days() == ()
    expected = _cross(acc, last + timedelta(minutes=10), "2027-03-10", monkeypatch)
    acc.add(last + timedelta(minutes=20), BUSY, 5.0, PRICE, TZ, WEAR)
    (sealed,) = acc.sealed_days()
    assert sealed.date == "2027-03-10" and sealed.complete is True
    assert sealed.incomplete_minutes == 0.0 and sealed.steps > 0
    assert abs(sealed.total_eur - expected) < 1e-9
    parts = sealed.import_saving_eur + sealed.export_gain_eur + sealed.wear_eur
    assert abs(parts + sealed.soc_adjust_eur - sealed.total_eur) < 1e-9


def test_month_end_seals_the_31st_before_the_flows_are_dropped(monkeypatch) -> None:
    acc = NetReturnAccumulator()
    last = _drive(acc, datetime(2027, 3, 31, 22, 0, tzinfo=TZ), 12)
    expected = _cross(acc, last + timedelta(minutes=10), "2027-03-31", monkeypatch)
    (sealed,) = acc.sealed_days()
    assert sealed.date == "2027-03-31"
    assert abs(sealed.total_eur - expected) < 1e-9
    assert all(f.start.month == 4 for f in acc._flows)


def test_sealed_days_survive_a_round_trip_in_another_month() -> None:
    acc = NetReturnAccumulator()
    last = _drive(acc, datetime(2027, 3, 31, 22, 0, tzinfo=TZ), 13)
    doc = json.loads(json.dumps(acc.to_dict(last, TZ)))
    later = datetime(2027, 5, 2, 9, 0, tzinfo=TZ)  # another month than the doc
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is False
    assert fresh.sealed_days() == acc.sealed_days() != ()
    assert fresh.to_dict(later, TZ)["flows"] == []


def test_more_than_400_days_are_trimmed_oldest_first() -> None:
    days = [
        SealedDay(
            (datetime(2026, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d"),
            0.1,
            0.2,
            -0.05,
            0.0,
            0.25,
            96,
            0.0,
            True,
        )
        for i in range(SEALED_DAYS_KEPT + 5)
    ]
    doc = {"version": 1, "month": "2027-03", "sealed_days": [d.to_dict() for d in days]}
    acc = NetReturnAccumulator()
    acc.restore(doc, NOW, TZ)
    kept = acc.sealed_days()
    assert len(kept) == SEALED_DAYS_KEPT
    assert kept[0] == days[5] and kept[-1] == days[-1]


def test_restart_with_an_unsealed_earlier_day_seals_it_once() -> None:
    acc = NetReturnAccumulator()
    last = _drive(acc, datetime(2027, 3, 10, 22, 0, tzinfo=TZ), 12)
    expected = _day_total(acc, "2027-03-10")
    doc = json.loads(json.dumps(acc.to_dict(last, TZ)))
    assert doc["sealed_days"] == [] and doc["day"] == "2027-03-10"
    morning = datetime(2027, 3, 11, 8, 0, tzinfo=TZ)
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, morning, TZ) is True
    fresh.add(morning, BUSY, 5.0, PRICE, TZ, WEAR)
    fresh.add(morning + timedelta(minutes=10), BUSY, 5.0, PRICE, TZ, WEAR)
    (sealed,) = fresh.sealed_days()
    assert sealed.date == "2027-03-10"
    assert abs(sealed.total_eur - expected) < 1e-9


def test_old_document_without_sealed_days_loads() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    del doc["sealed_days"], doc["day"]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh.sealed_days() == ()


def test_a_corrupt_sealed_day_record_is_skipped_and_valid_ones_are_kept() -> None:
    # Since #2148 the sealed days are restored per record: one unusable record
    # is skipped (and counted in ``restore_info``) instead of failing the
    # whole restore.
    acc = NetReturnAccumulator()
    last = _drive(acc, datetime(2027, 3, 10, 22, 0, tzinfo=TZ), 13)
    (valid,) = acc.sealed_days()
    assert valid.date == "2027-03-10"
    doc = json.loads(json.dumps(acc.to_dict(last, TZ)))
    doc["sealed_days"].append({"date": "2027-03-09"})
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, last, TZ) is True
    assert fresh.sealed_days() == (valid,)
    assert fresh.restore_info["sealed_days_skipped"] == 1
    assert fresh.restore_info["sealed_days_restored"] == 1
    assert fresh.restore_info["reason"] is None


def test_only_corrupt_sealed_day_records_restore_no_sealed_day() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    doc["sealed_days"] = [{"date": "2027-03-09"}]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh.sealed_days() == ()
    assert fresh.restore_info["sealed_days_skipped"] == 1
    assert fresh.restore_info["sealed_days_restored"] == 0


def test_a_day_with_incomplete_minutes_is_flagged() -> None:
    acc = NetReturnAccumulator()
    acc.add(datetime(2027, 3, 10, 22, 0, tzinfo=TZ), BUSY, 5.0, PRICE, TZ, WEAR)
    _drive(acc, datetime(2027, 3, 10, 22, 10, tzinfo=TZ), 3)
    gap = datetime(2027, 3, 10, 23, 20, tzinfo=TZ)  # 50 min gap: not integrated
    acc.add(gap, BUSY, 5.0, PRICE, TZ, WEAR)
    acc.add(gap + timedelta(minutes=10), BUSY, 5.0, PRICE, TZ, WEAR)  # 23:30
    acc.add(gap + timedelta(minutes=20), BUSY, 5.0, PRICE, TZ, WEAR)  # 23:40
    acc.add(gap + timedelta(minutes=30), BUSY, 5.0, PRICE, TZ, WEAR)  # 23:50
    acc.add(gap + timedelta(minutes=40), BUSY, 5.0, PRICE, TZ, WEAR)  # 00:00
    (sealed,) = acc.sealed_days()
    assert sealed.complete is False
    assert sealed.incomplete_minutes == 50.0


def test_reset_moments_survive_a_round_trip_and_old_documents_load() -> None:
    acc = NetReturnAccumulator()
    last = _drive(acc, datetime(2027, 3, 10, 22, 0, tzinfo=TZ), 3)
    doc = json.loads(json.dumps(acc.to_dict(last, TZ)))
    assert doc["last_reset_day"] == "2027-03-10T00:00:00+01:00"
    assert doc["last_reset_month"] == "2027-03-01T00:00:00+01:00"
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, last, TZ) is True
    assert fresh.snapshot_fields()["net_today_reset"] == datetime(
        2027, 3, 10, tzinfo=TZ
    )
    assert fresh.snapshot_fields()["net_month_reset"] == datetime(2027, 3, 1, tzinfo=TZ)
    del doc["last_reset_day"], doc["last_reset_month"]
    older = NetReturnAccumulator()
    assert older.restore(doc, last, TZ) is True
    assert older.snapshot_fields()["net_today_reset"] is None


def test_naive_reset_moment_makes_the_document_unusable() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    doc["last_reset_day"] = "2027-03-10T00:00:00"
    assert NetReturnAccumulator().restore(doc, later, TZ) is False


# --- per-quarter trade ledger (campaign trade result) -------------------------

LEDGER_START = datetime(2027, 3, 10, 9, 0, tzinfo=TZ)
TRADING = SimpleNamespace(
    house_load_w=0.0,
    pv_w=0.0,
    grid_import_w=2000.0,
    grid_export_w=1000.0,
    battery_charge_w=0.0,
    battery_discharge_w=0.0,
)


def _trade_acc() -> tuple[NetReturnAccumulator, datetime]:
    """Five-minute refreshes for one hour: 2 kW import, 1 kW export at 0.3 / 0.1."""
    acc = NetReturnAccumulator()
    at = LEDGER_START
    for i in range(13):
        at = LEDGER_START + timedelta(minutes=5 * i)
        acc.add(at, TRADING, 5.0, (0.3, 0.1), TZ, 0.0)
    return acc, at


def test_trade_result_is_flows_times_prices() -> None:
    acc, _ = _trade_acc()
    end = LEDGER_START + timedelta(minutes=45)
    # 0.75 h: import 1.5 kWh at 0.3, export 0.75 kWh at 0.1
    assert acc.trade_result_eur(LEDGER_START, end, TZ) == pytest.approx(
        0.1 * 0.75 - 0.3 * 1.5, abs=1e-9
    )


def test_trade_result_survives_a_restart_and_keeps_sealed_days() -> None:
    acc, at = _trade_acc()
    acc._sealed_days = [SealedDay.from_dict(_sealed_dict())]
    doc = json.loads(json.dumps(acc.to_dict(at, TZ)))
    assert "trade_ledger" in doc and doc["sealed_days"]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, at, TZ) is True
    end = LEDGER_START + timedelta(minutes=45)
    assert fresh.trade_result_eur(LEDGER_START, end, TZ) == pytest.approx(-0.375)
    assert len(fresh.sealed_days()) == 1


def test_trade_result_is_none_without_a_stored_ledger() -> None:
    acc, at = _trade_acc()
    doc = acc.to_dict(at, TZ)
    del doc["trade_ledger"]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, at, TZ) is True
    assert fresh.trade_result_eur(LEDGER_START, at, TZ) is None


def test_trade_result_is_none_after_a_month_rollover_restore() -> None:
    acc, at = _trade_acc()
    doc = acc.to_dict(at, TZ)
    fresh = NetReturnAccumulator()
    later = at + timedelta(days=30)
    assert fresh.restore(doc, later, TZ) is False
    assert fresh.trade_result_eur(LEDGER_START, at, TZ) is None


def test_trade_result_is_none_before_the_ledger_began_or_with_gaps() -> None:
    acc, at = _trade_acc()
    early = LEDGER_START - timedelta(minutes=30)
    assert acc.trade_result_eur(early, at, TZ) is None
    acc.add(at + timedelta(minutes=40), TRADING, 5.0, (0.3, 0.1), TZ, 0.0)
    assert acc.trade_result_eur(LEDGER_START, at, TZ) is None


def test_corrupt_ledger_leaves_the_rest_of_the_document() -> None:
    acc, at = _trade_acc()
    doc = acc.to_dict(at, TZ)
    doc["trade_ledger"] = {"quarters": [["2027-03-10T09:00:00+01:00", "x"]]}
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, at, TZ) is True
    assert fresh.trade_result_eur(LEDGER_START, at, TZ) is None


def _sealed_dict() -> dict:
    return SealedDay("2027-03-09", 1.0, 0.5, -0.1, 0.0, 1.4, 96, 0.0, True).to_dict()


def test_seal_pass_writes_soc_endpoints_and_rate(monkeypatch) -> None:
    acc = NetReturnAccumulator()
    seal = acc._seal_finished_days
    monkeypatch.setattr(acc, "_seal_finished_days", lambda *a, **k: None)
    start = datetime(2027, 3, 10, 22, 0, tzinfo=TZ)
    for i in range(30):  # 22:00 on the 10th to 02:50 on the 11th
        acc.add(
            start + timedelta(minutes=10 * i), BUSY, 5.0 - 0.01 * i, PRICE, TZ, WEAR
        )
    for i in range(30, 60):  # the 11th continues, then the 12th is today
        acc.add(
            start + timedelta(minutes=10 * i), BUSY, 5.0 - 0.01 * i, PRICE, TZ, WEAR
        )
    assert acc._flows[-1].start.astimezone(TZ).day == 11
    monkeypatch.undo()
    now = datetime(2027, 3, 12, 8, 0, tzinfo=TZ)
    # Each day carries the rate of its own last known price (#4605).
    for day in (10, 11):
        acc._known_prices[datetime(2027, 3, day, 23, 45, tzinfo=TZ)] = (0.3, 0.12)
    seal(now, TZ, WEAR, (0.3, 0.05))
    first, second = acc.sealed_days()
    rate = acc._stored_value((0.3, 0.12))
    assert first.soc_start_kwh == acc._soc_start
    assert second.soc_start_kwh == first.soc_end_kwh
    assert first.soc_end_kwh != first.soc_start_kwh
    for day in (first, second):
        assert day.stored_value_rate_eur_kwh == rate
        diff = day.soc_end_kwh - day.soc_start_kwh
        assert abs(diff * day.stored_value_rate_eur_kwh - day.soc_adjust_eur) < 1e-9
    assert SealedDay.from_dict(second.to_dict()) == second


def test_sealed_day_soc_fields_default_to_none_in_old_documents() -> None:
    old = SealedDay.from_dict(_sealed_dict())
    assert old.soc_start_kwh is None and old.soc_end_kwh is None
    assert old.stored_value_rate_eur_kwh is None
    assert "soc_start_kwh" not in old.to_dict()
    data = {**_sealed_dict(), "soc_start_kwh": float("nan")}
    with pytest.raises(ValueError, match="soc_start_kwh"):
        SealedDay.from_dict(data)


def test_a_day_without_flows_keeps_its_soc_and_books_no_stored_value() -> None:
    # The accumulator buckets only days that hold flows, so an empty day is the
    # net-return identity itself: the end SoC equals the start SoC.
    result = net_return([], [], WEAR, 4.2, 0.11)
    assert result.soc_adjust_eur == 0.0
    sealed = SealedDay("2027-03-09", 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0, True)
    assert sealed.soc_start_kwh is None and sealed.soc_end_kwh is None


# --- incomplete_reasons (#4937) ---


def _sealed_gap_day() -> NetReturnAccumulator:
    """A day with a 40-minute flow gap, sealed by crossing midnight."""
    acc = NetReturnAccumulator()
    start = datetime(2027, 3, 10, 22, 0, tzinfo=TZ)
    acc.add(start, BUSY, 5.0, PRICE, TZ, WEAR)
    acc.add(start + timedelta(minutes=40), BUSY, 5.0, PRICE, TZ, WEAR)
    at = start + timedelta(minutes=40)
    while at < datetime(2027, 3, 11, 0, 30, tzinfo=TZ):
        at += timedelta(minutes=10)
        acc.add(at, BUSY, 5.0, PRICE, TZ, WEAR)
    return acc


def test_flow_gap_minutes_are_recorded_as_measurement_gap() -> None:
    acc, _later = _with_gap()
    assert acc._incomplete_reasons == {"2027-03-10": {"measurement_gap": 40.0}}


def test_unpriced_quarter_minutes_are_recorded_as_unpriced_quarter() -> None:
    acc = NetReturnAccumulator()
    acc.add(NOW, OK, 5.0, (0.3, 0.1), TZ, 0.0, quarter_prices={})
    acc.add(
        NOW + timedelta(minutes=10), OK, 5.0, (0.3, 0.1), TZ, 0.0, quarter_prices={}
    )
    causes = acc._incomplete_reasons["2027-03-10"]
    assert set(causes) == {"unpriced_quarter"}
    assert causes["unpriced_quarter"] == pytest.approx(
        acc._incomplete_minutes["2027-03-10"]
    )
    assert causes["unpriced_quarter"] > 0


def test_reasons_survive_a_store_round_trip() -> None:
    acc, later = _with_gap()
    doc = json.loads(json.dumps(acc.to_dict(later, TZ)))
    assert doc["incomplete_reasons"] == {"2027-03-10": {"measurement_gap": 40.0}}
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh._incomplete_reasons == acc._incomplete_reasons


def test_document_without_incomplete_reasons_still_restores() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    del doc["incomplete_reasons"]
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, later, TZ) is True
    assert fresh._incomplete_reasons == {}
    assert fresh.incomplete_minutes(later, TZ) == (40.0, 40.0)


def test_corrupt_incomplete_reasons_start_empty() -> None:
    acc, later = _with_gap()
    doc = acc.to_dict(later, TZ)
    doc["incomplete_reasons"] = {"2027-03-10": {"measurement_gap": "x"}}
    assert NetReturnAccumulator().restore(doc, later, TZ) is False


def test_sealed_day_carries_the_reasons_and_round_trips() -> None:
    acc = _sealed_gap_day()
    (sealed,) = acc.sealed_days()
    assert sealed.complete is False
    assert sealed.incomplete_reasons == {"measurement_gap": 40.0}
    again = SealedDay.from_dict(json.loads(json.dumps(sealed.to_dict())))
    assert again.incomplete_reasons == {"measurement_gap": 40.0}


def test_sealed_day_without_reasons_key_loads_as_none() -> None:
    (sealed,) = _sealed_gap_day().sealed_days()
    data = sealed.to_dict()
    del data["incomplete_reasons"]
    assert SealedDay.from_dict(data).incomplete_reasons is None
    data["incomplete_reasons"] = {"x": -1}
    assert SealedDay.from_dict(data).incomplete_reasons is None


def test_reasons_survive_merge_sealed() -> None:
    (sealed,) = _sealed_gap_day().sealed_days()
    merged = NetReturnAccumulator._merge_sealed([], [sealed])
    assert merged[0].incomplete_reasons == {"measurement_gap": 40.0}


def test_month_cleanup_removes_reasons_of_earlier_months() -> None:
    acc, _later = _with_gap()
    acc._drop_old_months(datetime(2027, 4, 2, 9, 0, tzinfo=TZ), TZ)
    assert acc._incomplete_reasons == {}
    assert acc._incomplete_minutes == {}


def test_ledger_only_day_seals_complete_with_empty_reasons() -> None:
    """A day only in ``_ledger_incomplete_days`` has no tallied minutes (AC-5)."""
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    acc = NetReturnAccumulator()
    acc._ledger_incomplete_days.add("2027-03-10")
    last = _drive(acc, datetime(2027, 3, 10, 22, 0, tzinfo=TZ), 12)
    acc.add(last + timedelta(minutes=10), BUSY, 5.0, PRICE, TZ, WEAR)
    acc.add(last + timedelta(minutes=20), BUSY, 5.0, PRICE, TZ, WEAR)
    assert "2027-03-10" not in acc._incomplete_minutes
    assert "2027-03-10" not in acc._incomplete_reasons
    (sealed,) = acc.sealed_days()
    assert sealed.complete is True and sealed.incomplete_minutes == 0.0
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(net_return=acc),
        config=SimpleNamespace(battery_investment_date=None),
    )
    (entry,) = _payback_window_block(coord)["days"]
    assert entry["date"] == "2027-03-10"
    assert entry["complete"] is True and entry["reasons"] == {}
