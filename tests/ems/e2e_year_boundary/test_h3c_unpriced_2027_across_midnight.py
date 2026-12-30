"""H3c year-boundary proof: with no 2027 energy tax the plan does not trade on 2027.

The registry holds the 2027 energy tax as ``announced`` and the user has not
confirmed one, so the all-in price service cannot price a 2027 quarter
(``AllInPriceService`` raises ``ValueError``; the LP price path keeps the fallback
price and flags the interval unconfirmed instead). Same eight rounds as H3 (23:00 on
31-12 to 00:45 on 1-1). The 2027 quarters carry a very cheap and a very dear price,
so a trade on a fallback price would be profitable and visible.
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


async def test_h3c_no_profit_trading_on_2027_when_the_energy_tax_is_unknown(
    build_harness, monkeypatch
) -> None:
    _announce_2027_tax(monkeypatch)
    # The harness fixture confirms every step; this test is about the real gate.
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
    for record, quarter, attrs in rounds:
        where = record.local.strftime("%d-%m %H:%M")
        assert record.plan_available is True, where
        assert record.plan_reason is None, where
        # The reason is recorded on the plan quarter, not swallowed.
        assert quarter["benefit_reason"] == "missing_energy_tax", where
        # No sale for profit, on either side of midnight.
        assert record.plan_action != ECONOMIC_ACTION_EXPORT, where
        assert quarter["export_kw"] == 0.0, where
        if record.local.year == 2027:
            # Nothing is commanded on a 2027 quarter, whatever the plan says.
            assert record.dispatch_mode != "dispatch", where
            assert record.dispatch_power_kw == 0.0, where
            # A charge there is at most the top-up to the reserve, never a grid
            # charge for profit on the very cheap 2027 price.
            if record.plan_action == ACTION_CHARGE:
                assert quarter["soc_pct"] <= attrs["reserve_pct"] + 1.0, where
        else:
            # 2026 quarters keep a plan that the dispatch follows.
            _check_round(record, RENEWED)
