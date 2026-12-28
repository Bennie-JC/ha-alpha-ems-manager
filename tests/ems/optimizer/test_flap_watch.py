"""Pure shadow detection of planner flaps (#4668)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.flap_watch import (
    MAX_FLAPS,
    detect_flaps,
    merge_flaps,
)

T0 = datetime(2026, 12, 28, 2, 30, tzinfo=UTC)
Q = timedelta(minutes=15)
NOW = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
# Night fixture of 28-12: 03:00 at 0.1311, 03:30 at 0.12988 EUR/kWh.
PRICE = {T0 + i * Q: p for i, p in enumerate([0.14, 0.1311, 0.13, 0.12988, 0.14])}
X, Y = T0 + 2 * Q, T0 + 4 * Q


def _cur(**charge: float) -> dict[datetime, float]:
    cur = dict.fromkeys(PRICE, 0.0)
    for k, v in charge.items():
        cur[{"x": X, "y": Y, "z": T0 + 3 * Q}[k]] = v
    return cur


def test_one_record_with_the_advantage() -> None:
    price = dict(PRICE)
    price[X], price[Y] = 0.1311, 0.12988
    [rec] = detect_flaps({X: 1.2}, _cur(y=1.2), price, NOW)
    assert rec["quarter_from"] == X.isoformat()
    assert rec["quarter_to"] == Y.isoformat()
    assert rec["price_from"] == 0.1311 and rec["price_to"] == 0.12988
    assert rec["advantage_eur_kwh"] == pytest.approx(0.0012, abs=5e-5)
    assert rec["energy_kwh"] == 1.2
    assert rec["detected_at"] == NOW.isoformat()


def test_no_record_when_x_still_charges() -> None:
    assert detect_flaps({X: 1.2}, _cur(x=1.2, y=1.2), PRICE, NOW) == []


def test_no_record_when_energy_differs() -> None:
    assert detect_flaps({X: 1.2}, _cur(y=2.4), PRICE, NOW) == []
    assert detect_flaps({X: 1.2}, _cur(y=0.4), PRICE, NOW) == []


def test_no_record_without_previous_charge() -> None:
    assert detect_flaps({}, _cur(y=1.2), PRICE, NOW) == []


def test_no_record_for_a_past_quarter_or_a_dearer_target() -> None:
    gone = T0 - Q
    assert detect_flaps({gone: 1.2}, _cur(y=1.2), PRICE, NOW) == []
    price = dict(PRICE)
    price[Y] = price[X] + 0.01
    assert detect_flaps({X: 1.2}, _cur(y=1.2), price, NOW) == []
    assert detect_flaps({X: 1.2}, _cur(y=1.2), {X: 0.1}, NOW) == []


def test_each_target_pairs_once() -> None:
    price = {**PRICE, Y: 0.10}
    recs = detect_flaps({X: 1.2, T0 + Q: 1.2}, _cur(y=1.2), price, NOW)
    assert len(recs) == 1


def test_merge_dedups_and_caps() -> None:
    price = dict(PRICE)
    price[X], price[Y] = 0.1311, 0.12988
    found = detect_flaps({X: 1.2}, _cur(y=1.2), price, NOW)
    once = merge_flaps([], found)
    assert merge_flaps(once, found) == once
    many = [
        {"quarter_from": f"a{i}", "quarter_to": f"b{i}"} for i in range(MAX_FLAPS + 10)
    ]
    capped = merge_flaps([], many)
    assert (
        len(capped) == MAX_FLAPS and capped[-1]["quarter_from"] == f"a{MAX_FLAPS + 9}"
    )


def test_apply_keep_charging_is_pure_and_off_at_zero() -> None:
    """#4669: threshold 0 returns the very same steps; the input is not mutated."""
    from custom_components.alpha_ems_manager.ems.optimizer.flap_watch import (
        KeepLimits,
        apply_keep_charging,
    )
    from tests.test_ems_live_steering import _charge_outcome

    steps = _charge_outcome(0.0, 1.2).plan.steps
    lim = KeepLimits(0.25, 1.25, 0.1, 9.5, lambda i: 1.0, lambda e: e * 0.97)
    prices = {T0 + i * Q: p for i, p in enumerate([0.1311, 0.12988, 0.3, 0.3])}
    prev = {T0: 1.2}
    out, applied = apply_keep_charging(steps, T0, Q, prev, prices, 0.0, lim)
    assert out == steps and applied == []
    out, applied = apply_keep_charging(steps, T0, Q, prev, prices, 0.001, lim)
    assert out == steps and applied == []  # advantage 0.0012 is above 0.001
    out, applied = apply_keep_charging(steps, T0, Q, prev, prices, 0.005, lim)
    assert len(applied) == 1
    assert out[0].charge_ac_kwh == pytest.approx(1.2) and out[1].charge_ac_kwh == 0.0
    assert steps[1].charge_ac_kwh == pytest.approx(1.2)
