"""Wear rate stored per sealed day, and its documented rule."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.net_return import (
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = ZoneInfo("Europe/Amsterdam")
DOCS = Path(__file__).resolve().parent.parent / "docs"


def _day(rate):
    return SealedDay("2026-03-01", 1.0, 0.5, -0.1, 0.0, 1.4, 96, 0.0, True,
                     wear_rate_eur_per_dc_kwh=rate)  # fmt: skip


def test_round_trip_and_old_documents():
    day = _day(0.053)
    assert SealedDay.from_dict(day.to_dict()) == day
    old = _day(None)
    assert "wear_rate_eur_per_dc_kwh" not in old.to_dict()
    assert SealedDay.from_dict(old.to_dict()).wear_rate_eur_per_dc_kwh is None
    for bad in (float("nan"), float("inf"), -0.1):
        with pytest.raises(ValueError, match="wear rate"):
            SealedDay.from_dict({**day.to_dict(), "wear_rate_eur_per_dc_kwh": bad})


_INPUTS = {
    "cpy_est": 120.0, "evidence_days": 20, "marginal_factor": 0.8,
    "average": 0.06, "basis": "marginal", "cpy_known": True,
}  # fmt: skip


def test_wear_inputs_round_trip_with_and_without():
    with_inputs = SealedDay(
        "2026-03-01", 1.0, 0.5, -0.1, 0.0, 1.4, 96, 0.0, True,
        wear_rate_eur_per_dc_kwh=0.05, wear_inputs=dict(_INPUTS),
    )  # fmt: skip
    data = with_inputs.to_dict()
    assert data["wear_inputs"] == _INPUTS
    assert SealedDay.from_dict(data) == with_inputs
    plain = _day(0.05)
    assert "wear_inputs" not in plain.to_dict()
    loaded = SealedDay.from_dict(plain.to_dict())
    assert loaded == plain
    assert loaded.wear_inputs is None
    with pytest.raises(TypeError, match="wear inputs"):
        SealedDay.from_dict({**data, "wear_inputs": 5})


def test_seal_stores_wear_inputs_and_leaves_rate_and_wear_unchanged():
    start = datetime(2026, 3, 10, 22, 0, tzinfo=UTC)
    with_inputs = NetReturnAccumulator()
    without = NetReturnAccumulator()
    for acc, inputs in ((with_inputs, _INPUTS), (without, None)):
        now = start
        flows = PowerFlows(
            house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
            battery_discharge_w=0.0, grid_import_w=1000.0, grid_export_w=0.0,
        )  # fmt: skip
        for _ in range(4 * 30):
            acc.add(
                now, flows, 5.0, (0.30, 0.10), TZ, 0.053, None, None,
                wear_inputs=inputs,
            )  # fmt: skip
            now += timedelta(minutes=15)
    a, b = with_inputs.sealed_days(), without.sealed_days()
    assert a
    assert all(d.wear_inputs == _INPUTS for d in a)
    assert all(d.wear_inputs is None for d in b)
    for x, y in zip(a, b, strict=True):
        assert (x.wear_rate_eur_per_dc_kwh, x.wear_eur, x.total_eur) == (
            y.wear_rate_eur_per_dc_kwh,
            y.wear_eur,
            y.total_eur,
        )


def test_wear_inputs_record_marks_unknown_cpy():
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runner import wear_inputs_record

    res = SimpleNamespace(
        inputs={
            "cpy_est": None, "evidence_days": 3, "marginal_factor": 1.0,
            "average_eur_per_dc_kwh": 0.0477, "wear_basis": "marginal",
        }
    )  # fmt: skip
    rec = wear_inputs_record(res)
    assert rec == {
        "cpy_est": None, "evidence_days": 3, "marginal_factor": 1.0,
        "average": 0.0477, "basis": "marginal", "cpy_known": False,
    }  # fmt: skip
    known = wear_inputs_record(SimpleNamespace(inputs={"cpy_est": 150.0}))
    assert known["cpy_known"] is True
    assert wear_inputs_record(None)["cpy_known"] is False


def _seal(acc, start, wear):
    now = start
    flows = PowerFlows(
        house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
        battery_discharge_w=0.0, grid_import_w=1000.0, grid_export_w=0.0,
    )  # fmt: skip
    for _ in range(4 * 30):
        acc.add(now, flows, 5.0, (0.30, 0.10), TZ, wear, None, None)
        now += timedelta(minutes=15)


def test_each_sealed_day_stores_the_rate_of_its_sealing_refresh():
    acc = NetReturnAccumulator()
    _seal(acc, datetime(2026, 3, 10, 22, 0, tzinfo=UTC), 0.053)
    first = {d.date: d.wear_rate_eur_per_dc_kwh for d in acc.sealed_days()}
    assert first
    assert set(first.values()) == {0.053}
    _seal(
        acc, datetime(2026, 3, 10, 22, 0, tzinfo=UTC) + timedelta(hours=30 * 6), 0.021
    )
    rates = {d.date: d.wear_rate_eur_per_dc_kwh for d in acc.sealed_days()}
    assert {rates[k] for k in first} == {0.053}
    assert 0.021 in rates.values()


@pytest.mark.parametrize(
    ("lang", "marker"), [("en", "sealed rate"), ("nl", "vastgelegd tarief")]
)
def test_docs_state_the_rule(lang, marker):
    assert marker in (DOCS / lang / "economics.md").read_text(encoding="utf-8")


# --- Reconciliation with the finance_days rows (#3198) -----------------------

from custom_components.alpha_ems_manager.ems.insight.day_history import (  # noqa: E402
    aggregate,
    build_day_row,
    decode_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.returns import (  # noqa: E402
    net_return_after_wear,
)
from custom_components.alpha_ems_manager.sensor_provider import (  # noqa: E402
    _summed_net,
)


def _discharge_days(rates):
    """Accumulator with one sealed day per rate; every day discharges."""
    acc = NetReturnAccumulator()
    flows = PowerFlows(
        house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
        battery_discharge_w=1000.0, grid_import_w=0.0, grid_export_w=0.0,
    )  # fmt: skip
    start = datetime(2026, 3, 1, 0, 0, tzinfo=TZ)
    for index, rate in enumerate(rates):
        now = start + timedelta(days=index)
        for _ in range(96):
            acc.add(now, flows, 5.0, (0.30, 0.10), TZ, rate, None, None)
            now += timedelta(minutes=15)
    # One refresh on the day after the last one seals them all.
    acc.add(now, flows, 5.0, (0.30, 0.10), TZ, rates[-1], None, None)
    return acc


def _finance_rows(sealed_days, skip=()):
    """Rows as the coordinator builds them: wear is the sealed cost, positive."""
    rows = []
    for day in sealed_days:
        wear = None if day.date in skip else -day.wear_eur
        rows.append(
            decode_row(
                encode_row(
                    build_day_row(day.date, "v", None, None, "x", None, wear, None)
                )
            )
        )
    return rows


def test_net_return_wear_equals_finance_days_wear_same_days_and_rates():
    acc = _discharge_days([0.05, 0.05, 0.02, 0.07])
    days = acc.sealed_days()
    assert len(days) >= 3
    net = _summed_net(tuple(days))
    reading = net_return_after_wear(net, period=f"{days[0].date}/{days[-1].date}")
    wear_basis = reading.basis["wear_eur"]
    assert wear_basis < 0  # the net-return side stores wear as a negative return
    week = sum(
        group["wear_eur"] for group in aggregate(_finance_rows(days), "week").values()
    )
    assert week > 0  # the finance side carries a positive cost
    assert week == pytest.approx(-wear_basis)
    assert week == pytest.approx(sum(-d.wear_eur for d in days))
    # identical rates: the sealed rate times the sealed discharge, per day
    for day in days:
        assert day.wear_rate_eur_per_dc_kwh is not None


def test_a_day_sealed_twice_counts_its_wear_once():
    acc = _discharge_days([0.05, 0.05])
    once = acc.sealed_days()
    live = [SealedDay.from_dict({**once[0].to_dict(), "wear_eur": once[0].wear_eur})]
    merged = acc._merge_sealed(once, live)
    assert [d.date for d in merged] == sorted({d.date for d in merged})
    assert sum(d.wear_eur for d in merged) == pytest.approx(
        sum(d.wear_eur for d in once)
    )
    rows = _finance_rows(merged)
    assert len({r.date for r in rows}) == len(rows)


def test_a_day_without_wear_is_left_out_of_the_finance_sum_not_zeroed():
    acc = _discharge_days([0.05, 0.05, 0.05])
    days = acc.sealed_days()
    skipped = days[0].date
    rows = _finance_rows(days, skip={skipped})
    assert rows[0].wear_eur is None
    assert rows[0].reasons["wear_eur"] == "no_input"
    total = sum(g["wear_eur"] for g in aggregate(rows, "month").values())
    # the finance sum covers exactly the days that carry wear
    assert total == pytest.approx(-sum(d.wear_eur for d in days if d.date != skipped))
    only_none = aggregate(rows[:1], "month")
    assert next(iter(only_none.values()))["wear_eur"] is None


_UNKNOWN = {**_INPUTS, "cpy_est": None, "cpy_known": False}
_FLOWS = PowerFlows(
    house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
    battery_discharge_w=0.0, grid_import_w=1000.0, grid_export_w=0.0,
)  # fmt: skip


def _refresh(acc, now, rate, inputs):
    acc.add(now, _FLOWS, 5.0, (0.30, 0.10), TZ, rate, None, None, wear_inputs=inputs)


def _feed_day(acc, start, rate, inputs):
    """Refreshes every 15 min from ``start`` until local midnight, inclusive."""
    now = start
    while now.astimezone(TZ).day == start.astimezone(TZ).day:
        _refresh(acc, now, rate, inputs)
        now += timedelta(minutes=15)
    return now


def test_unknown_estimate_defers_the_seal_until_known():
    acc = NetReturnAccumulator()
    now = _feed_day(acc, datetime(2026, 3, 10, 8, 0, tzinfo=UTC), 0.053, _INPUTS)
    assert not acc.sealed_days()
    _refresh(acc, now, 0.0477, _UNKNOWN)
    assert acc.sealed_days() == ()
    assert acc._day != "2026-03-11"
    seal = acc.last_seal()
    assert seal["outcome"] == "deferred"
    assert seal["reason"] == "wear_estimate_unknown"
    now += timedelta(minutes=15)
    _refresh(acc, now, 0.0211, _INPUTS)
    days = acc.sealed_days()
    assert days
    assert {d.wear_rate_eur_per_dc_kwh for d in days} == {0.0211}
    assert all(d.wear_inputs == _INPUTS for d in days)
    assert acc.last_seal()["outcome"] == "sealed"


def test_never_known_estimate_seals_with_fallback_at_the_cap():
    from custom_components.alpha_ems_manager.net_return import (
        SEAL_DEFER_MAX_REFRESHES as CAP,
    )

    acc = NetReturnAccumulator()
    now = _feed_day(acc, datetime(2026, 3, 10, 8, 0, tzinfo=UTC), 0.0477, _UNKNOWN)
    for _ in range(CAP):
        _refresh(acc, now, 0.0477, _UNKNOWN)
        assert acc.sealed_days() == ()
        assert acc.last_seal()["outcome"] == "deferred"
        now += timedelta(minutes=15)
    _refresh(acc, now, 0.0477, _UNKNOWN)
    days = acc.sealed_days()
    assert days
    assert all(d.wear_inputs["cpy_known"] is False for d in days)
    assert {d.wear_rate_eur_per_dc_kwh for d in days} == {0.0477}


def test_post_cap_seal_stores_the_resolver_prior_rate():
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        resolve_wear_dc,
    )
    from custom_components.alpha_ems_manager.net_return import (
        SEAL_DEFER_MAX_REFRESHES as CAP,
    )

    opts = {
        "battery_investment_eur": 10000,
        "battery_subsidy_eur": 0,
        "expected_life_cycles": 10000,
    }
    unknown = resolve_wear_dc(opts, 20.0, "option", 1.0, 1.0, None, None)
    prior = resolve_wear_dc(opts, 20.0, "option", 1.0, 1.0, None, 365.0)
    rate = unknown.eur_per_dc_kwh
    assert rate == prior.eur_per_dc_kwh
    acc = NetReturnAccumulator()
    now = _feed_day(acc, datetime(2026, 3, 10, 8, 0, tzinfo=UTC), rate, _UNKNOWN)
    for _ in range(CAP):
        _refresh(acc, now, rate, _UNKNOWN)
        assert acc.sealed_days() == ()
        now += timedelta(minutes=15)
    _refresh(acc, now, rate, _UNKNOWN)
    days = acc.sealed_days()
    assert days
    assert all(d.wear_inputs["cpy_known"] is False for d in days)
    assert {d.wear_rate_eur_per_dc_kwh for d in days} == {rate}
    # write-once: a later refresh with another rate never re-rates the day
    now += timedelta(minutes=15)
    _refresh(acc, now, 0.5, _INPUTS)
    assert {d.wear_rate_eur_per_dc_kwh for d in acc.sealed_days()} >= {rate}
    assert all(
        d.wear_rate_eur_per_dc_kwh == rate
        for d in acc.sealed_days()
        if d.date == days[0].date
    )


def test_month_boundary_day_is_sealed_at_once_not_lost():
    acc = NetReturnAccumulator()
    now = _feed_day(acc, datetime(2026, 3, 31, 0, 0, tzinfo=UTC), 0.0477, _UNKNOWN)
    assert now.astimezone(TZ).strftime("%Y-%m-%d") == "2026-04-01"
    _refresh(acc, now, 0.0477, _UNKNOWN)
    days = acc.sealed_days()
    assert [d.date for d in days if d.date == "2026-03-31"] == ["2026-03-31"]
    assert acc.last_seal()["outcome"] == "sealed"
    assert days[-1].wear_inputs["cpy_known"] is False


def test_seal_deferral_cap_boundary_refreshes_11_12_13():
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        resolve_wear_dc,
    )

    opts = {
        "battery_investment_eur": 10000,
        "battery_subsidy_eur": 0,
        "expected_life_cycles": 10000,
    }
    rate = resolve_wear_dc(opts, 20.0, "option", 1.0, 1.0, None, None).eur_per_dc_kwh
    prior = resolve_wear_dc(opts, 20.0, "option", 1.0, 1.0, None, 365.0)
    assert rate == prior.eur_per_dc_kwh
    acc = NetReturnAccumulator()
    now = _feed_day(acc, datetime(2026, 3, 10, 8, 0, tzinfo=UTC), rate, _UNKNOWN)
    for refresh in range(1, 13):
        _refresh(acc, now, rate, _UNKNOWN)
        now += timedelta(minutes=15)
        if refresh in (11, 12):
            seal = acc.last_seal()
            assert seal["outcome"] == "deferred"
            assert seal["deferrals"] == refresh
            assert acc.sealed_days() == ()
    assert acc._seal_deferrals == 12
    _refresh(acc, now, rate, _UNKNOWN)
    assert acc.last_seal()["outcome"] == "sealed"
    assert acc._seal_deferrals == 0
    days = acc.sealed_days()
    assert days
    assert all(d.wear_inputs["cpy_known"] is False for d in days)
    assert {d.wear_rate_eur_per_dc_kwh for d in days} == {prior.eur_per_dc_kwh}


# --- Month value keeps the sealed wear of each day (#4130) -------------------


def _month_vs_parts(day_rates):
    """Feed one day per rate; the last day stays open (8 quarters).

    A day is sealed by the first refresh of the next day, with that refresh's
    rate, so the sealed rates are ``day_rates[1:]`` and the open day uses the
    last rate.
    """
    acc = NetReturnAccumulator()
    flows = PowerFlows(
        house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
        battery_discharge_w=1000.0, grid_import_w=0.0, grid_export_w=0.0,
    )  # fmt: skip
    start = datetime(2026, 3, 1, 0, 0, tzinfo=TZ)
    for index, rate in enumerate(day_rates):
        now = start + timedelta(days=index)
        steps = 8 if index == len(day_rates) - 1 else 96
        for _ in range(steps):
            today, month = acc.add(now, flows, 5.0, (0.30, 0.10), TZ, rate, None, None)
            now += timedelta(minutes=15)
    sealed = acc.sealed_days()
    sealed_real = sum(
        d.import_saving_eur + d.export_gain_eur + d.wear_eur for d in sealed
    )
    return acc, sealed, sealed_real, today, month


def test_month_wear_is_stored_sealed_wear_plus_open_days_at_current_rate():
    acc, sealed, sealed_real, today, month = _month_vs_parts([0.05, 0.02, 0.07, 0.09])
    assert len(sealed) == 3
    assert sealed[0].wear_eur / sealed[1].wear_eur == pytest.approx(0.02 / 0.07)
    assert month == pytest.approx(sealed_real + today)
    net = acc._net[1]
    assert net.wear_eur == pytest.approx(
        sum(d.wear_eur for d in sealed) + acc._net[0].wear_eur
    )


def test_month_value_is_unchanged_for_a_constant_rate():
    acc, _sealed, sealed_real, today, month = _month_vs_parts([0.05, 0.05, 0.05])
    assert month == pytest.approx(sealed_real + today)
    # no differing sealed day: the aggregate value is returned as is
    direct = acc._net[1]
    assert direct.realized_eur == pytest.approx(month)


def _attrs(field):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor

    snap = SimpleNamespace(
        net_month_eur=1.0,
        net_today_eur=1.0,
        net_month=None,
        net_today=None,
        incomplete_minutes_month=0.0,
        incomplete_minutes_today=0.0,
    )
    return sensor._ng_net_return_attributes(field)(SimpleNamespace(insight=snap))


def test_month_sensor_exposes_the_wear_basis_attribute():
    """The real attribute function, not source text (#4130 AC-3)."""
    assert _attrs("net_month")["wear_basis"] == "sealed_per_day+current_rate_open_days"
    assert "wear_basis" not in _attrs("net_today")


def test_restart_does_not_lose_flows_so_it_does_not_explain_a_wear_gap():
    """AC-4: a saved and restored month gives the same value and wear.

    The flows and sealed days are persisted (``to_dict``/``restore``), so a
    restart inside the month keeps the month figure. The month wear equals the
    ``net_return_after_wear`` wear over the same days: sealed wear as stored
    plus the open day. Any other difference comes from the period or rate.
    """
    acc, *_ = _month_vs_parts([0.05, 0.02, 0.07, 0.09])
    next_now = datetime(2026, 3, 4, 2, 0, tzinfo=TZ)
    fresh = NetReturnAccumulator()
    assert fresh.restore(acc.to_dict(next_now, TZ), next_now, TZ)
    flows = PowerFlows(
        house_load_w=1000.0, pv_w=0.0, battery_charge_w=0.0,
        battery_discharge_w=1000.0, grid_import_w=0.0, grid_export_w=0.0,
    )  # fmt: skip
    # the next refresh after the restart, at the same rate as before it
    _, m2 = fresh.add(next_now, flows, 5.0, (0.30, 0.10), TZ, 0.09, None, None)
    _, m1 = acc.add(next_now, flows, 5.0, (0.30, 0.10), TZ, 0.09, None, None)
    assert m2 == pytest.approx(m1)
    assert fresh._net[1].wear_eur == pytest.approx(acc._net[1].wear_eur)
    after = net_return_after_wear(
        _summed_net(tuple(fresh.sealed_days())), period="sealed"
    )
    assert fresh._net[1].wear_eur == pytest.approx(
        after.basis["wear_eur"] + fresh._net[0].wear_eur
    )
