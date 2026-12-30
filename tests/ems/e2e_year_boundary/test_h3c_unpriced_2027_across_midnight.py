"""H3c year-boundary proof: with no 2027 energy tax the plan does not trade on 2027.

The registry holds the 2027 energy tax as ``announced`` and the user has not
confirmed one, so the all-in price service cannot price a 2027 quarter
(``AllInPriceService`` raises ``ValueError``; the LP price path keeps the fallback
price and flags the interval unconfirmed instead). Same eight rounds as H3 (23:00 on
31-12 to 00:45 on 1-1). The 2027 quarters carry a very cheap and a very dear price,
so a trade on a fallback price would be profitable and visible.

Two runs share one price shape and one expected 2026 sequence: a control run with
the tax known (the harness default, every step confirmed) and the run with the tax
unknown. The control shows that the variable matters: with the tax known the cheap
2027 quarters are charged and dispatched; with it unknown they are not.

The one plan ``charge`` that remains on 2027 (00:00 and 00:15 local, market price
-0.20 in the override) is the planner restoring the reserve floor: the battery
sits below the 20 % reserve and the LP tops it up through the fallback price path
(``priced_intervals_checked`` keeps the supplier price and flags the interval).
Nothing is commanded for it, and it is small against the control's grid charge.
"""

from __future__ import annotations

import dataclasses
import datetime as dt

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    ECONOMIC_ACTION_EXPORT,
)
from custom_components.alpha_ems_manager.ems.tariffs import assessment
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from . import harness as h
from .test_h3_plan_continuity_across_midnight import FIRST, ROUNDS, _check_round
from .test_h3b_charge_discharge_across_midnight import RENEWED


def _announce_2027_tax(monkeypatch) -> None:
    bundled = load_bundled()
    rules = tuple(
        dataclasses.replace(y, status="announced") if y.year == 2027 else y
        for y in bundled.statutory_rules
    )
    monkeypatch.setattr(
        registry_notice, "_BUNDLED", dataclasses.replace(bundled, statutory_rules=rules)
    )


SHAPE = {
    "23:30": -0.20,
    "23:45": -0.20,
    "00:00": -0.20,
    "00:15": -0.20,
    "00:30": 1.5,
    "00:45": 1.5,
}


def _shape() -> dict[dt.datetime, float]:
    out = {}
    for i in range(96):
        t = FIRST + dt.timedelta(minutes=15 * i)
        key = t.strftime("%H:%M")
        out[t.astimezone(h.UTC)] = SHAPE.get(key, 0.5) if i < ROUNDS else 0.5
    return out


# The 2026 rounds of the control run (tax known): the cheap 23:30 and 23:45
# quarters are a grid charge that is dispatched (-4.2 kW, then -1.8 kW at the cap).
CONTROL_2026 = [
    ("23:00", "self_consume", "self_consumption", 0.0),
    ("23:15", "self_consume", "self_consumption", 0.0),
    ("23:30", "charge", "dispatch", -4.2),
    ("23:45", "charge", "dispatch", -1.8),
]
# The same rounds with the tax unknown. They do NOT keep the control's plan: with
# fewer than MIN_CONFIRMED_STEPS (96) confirmed 2026 quarters left, the whole
# window is blocked for arbitrage (``test_short_prefix_blocks_the_whole_window``),
# so 23:30 and 23:45 hold as well. Pinned as observed, reported as a finding.
UNKNOWN_TAX_2026 = [
    ("23:00", "hold", "self_consumption", 0.0),
    ("23:15", "hold", "self_consumption", 0.0),
    ("23:30", "hold", "self_consumption", 0.0),
    ("23:45", "hold", "self_consumption", 0.0),
]


async def _run(build_harness, monkeypatch, *, tax_unknown: bool) -> list:
    """Eight rounds; each item is (record, first plan quarter, series attributes)."""
    if tax_unknown:
        _announce_2027_tax(monkeypatch)
        # The harness fixture confirms every step; here the real gate is wanted.
        monkeypatch.setattr(ems_runner, "assess_tariffs", assessment.assess_tariffs)
        monkeypatch.setattr(
            ems_runner, "assess_tariffs_by_step", assessment.assess_tariffs_by_step
        )
    rig = await build_harness(env={}, price_override=_shape())
    await rig.advance_to(FIRST)
    rounds = []
    for _ in range(ROUNDS):
        (record,) = await rig.run_rounds(1)
        series = rig.hass.states.get("sensor.alpha_ems_lp_plan_series")
        rounds.append((record, series.attributes["quarters"][0], series.attributes))
    assert [r.local.strftime("%H:%M") for r, _q, _a in rounds] == [
        "23:00", "23:15", "23:30", "23:45", "00:00", "00:15", "00:30", "00:45",
    ]  # fmt: skip
    return rounds


def _sequence_2026(rounds) -> list:
    return [
        (r.local.strftime("%H:%M"), r.plan_action, r.dispatch_mode, r.dispatch_power_kw)
        for r, _q, _a in rounds
        if r.local.year == 2026
    ]


async def test_h3c_control_with_the_tax_known_trades_on_cheap_2027_quarters(
    build_harness, monkeypatch
) -> None:
    rounds = await _run(build_harness, monkeypatch, tax_unknown=False)
    assert _sequence_2026(rounds) == CONTROL_2026
    for record, quarter, _attrs in rounds:
        assert record.plan_available is True
        assert quarter["benefit_reason"] != "missing_energy_tax"
    by_time = {r.local.strftime("%H:%M"): r for r, _q, _a in rounds}
    # The variable matters: with the tax known the cheap 2027 quarters are a grid
    # charge that is dispatched, on a much larger power than a reserve top-up.
    for when in ("00:00", "00:15"):
        assert by_time[when].plan_action == ACTION_CHARGE, when
        assert by_time[when].dispatch_mode == "dispatch", when
        assert by_time[when].dispatch_power_kw < -1.0, when
    for _record, quarter, _attrs in rounds:
        if _record.local.year == 2027 and _record.plan_action == ACTION_CHARGE:
            assert quarter["battery_kw"] >= 4.0


async def test_h3c_no_profit_trading_on_2027_when_the_energy_tax_is_unknown(
    build_harness, monkeypatch
) -> None:
    rounds = await _run(build_harness, monkeypatch, tax_unknown=True)

    # The 2026 quarters differ from the control run: see UNKNOWN_TAX_2026.
    assert _sequence_2026(rounds) == UNKNOWN_TAX_2026
    assert _sequence_2026(rounds) != CONTROL_2026
    for record, quarter, attrs in rounds:
        where = record.local.strftime("%d-%m %H:%M")
        assert record.plan_available is True, where
        assert record.plan_reason is None, where
        # The reason is recorded on the plan quarter, not swallowed.
        assert quarter["benefit_reason"] == "missing_energy_tax", where
        # No sale for profit, on either side of midnight.
        assert record.plan_action != ECONOMIC_ACTION_EXPORT, where
        assert quarter["export_kw"] == 0.0, where
        if record.local.year == 2026:
            _check_round(record, RENEWED)
            continue
        # Nothing is commanded on a 2027 quarter, whatever the plan says.
        assert record.dispatch_mode != "dispatch", where
        assert record.dispatch_power_kw == 0.0, where
        if record.plan_action == ACTION_CHARGE:
            # Only the reserve top-up: it starts below the reserve, stays within a
            # point of it and is far below the control's grid charge.
            assert quarter["soc_start_pct"] < attrs["reserve_pct"], where
            assert quarter["soc_pct"] <= attrs["reserve_pct"] + 1.0, where
            assert 0.0 < quarter["battery_kw"] < 2.0, where
