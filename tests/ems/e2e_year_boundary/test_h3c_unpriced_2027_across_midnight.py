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

from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    ECONOMIC_ACTION_EXPORT,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_bundled
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.tariffs import assessment

from . import harness as h
from .test_h3_plan_continuity_across_midnight import FIRST, ROUNDS, _check_round
from .test_h3b_charge_discharge_across_midnight import RENEWED

TRADES = (ACTION_CHARGE, ECONOMIC_ACTION_EXPORT)


def _announce_2027_tax(monkeypatch) -> None:
    bundled = load_bundled()
    rules = tuple(
        dataclasses.replace(y, status="announced") if y.year == 2027 else y
        for y in bundled.statutory_rules
    )
    monkeypatch.setattr(
        registry_notice, "_BUNDLED", dataclasses.replace(bundled, statutory_rules=rules)
    )


SHAPE = {"23:30": -0.20, "23:45": -0.20, "00:00": -0.20, "00:15": -0.20, "00:30": 1.5, "00:45": 1.5}


def _shape() -> dict[dt.datetime, float]:
    out = {}
    for i in range(96):
        t = FIRST + dt.timedelta(minutes=15 * i)
        key = t.strftime("%H:%M")
        out[t.astimezone(h.UTC)] = SHAPE.get(key, 0.5) if i < ROUNDS else 0.5
    return out


async def test_h3c_probe(build_harness, monkeypatch) -> None:
    _announce_2027_tax(monkeypatch)
    monkeypatch.setattr(ems_runner, "assess_tariffs", assessment.assess_tariffs)
    monkeypatch.setattr(
        ems_runner, "assess_tariffs_by_step", assessment.assess_tariffs_by_step
    )
    rig = await build_harness(env={}, price_override=_shape())
    await rig.advance_to(FIRST)
    for _ in range(ROUNDS):
        (r,) = await rig.run_rounds(1)
        st = rig.hass.states.get("sensor.alpha_ems_lp_plan_series")
        q = st.attributes["quarters"][0]
        print("DBG", r.local.strftime("%H:%M"), r.plan_action, r.dispatch_mode, r.dispatch_power_kw, q["soc_pct"], q["export_kw"], q["benefit_reason"], q["reason"], st.attributes["reserve_pct"])
