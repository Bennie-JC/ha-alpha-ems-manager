"""The boiler planner draws the measured daily demand (shadow only, issue #3581).

Synthetic data only. Every test goes through ``ems_runner._boiler_build``.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    BOILER_AMBIENT_C,
    BOILER_DAILY_DRAW_KWH_TH,
    BOILER_DRAW_TH_CAP_KWH,
    BOILER_DRAW_TH_FLOOR_KWH,
    BOILER_LEGIONELLA_EXTRA_KWH,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_HEATING,
    cop_heating,
)
from custom_components.alpha_ems_manager.ems_runner import BOILER_STATE_ACTIVE
from tests.test_ems_shadow_runner import NOW

TANK = "sensor.tank"
OPTIONS = {CONF_BOILER_PLANNING_ENABLED: True, CONF_BOILER_TEMPERATURE_ENTITY: TANK}
# Defaults of the planner options: 200 l, 45..60 C.
COP_REF = 3.7
LOSS_TH_DAY = 0.002 * (52.5 - 15.0) * 200 * (4.186 / 3600.0) * 96  # 1.6744


def _coord(override=None, learned=None, tracker=None):
    extra = {} if learned is None else {"device_demand": {"boiler": learned}}
    return SimpleNamespace(
        hass=SimpleNamespace(
            states=SimpleNamespace(
                get=lambda eid: (
                    SimpleNamespace(state="50.0", attributes={})
                    if eid == TANK
                    else None
                )
            )
        ),
        config=SimpleNamespace(boiler_kwh_day_override=override),
        ems_learned=LearnedState(extra=extra),
        legionella_tracker=tracker or LegionellaTracker(),
    )


def _build(coord, steps=96):
    state, inputs = ems_runner._boiler_build(coord, OPTIONS, steps, NOW)
    assert state == BOILER_STATE_ACTIVE
    return inputs


def _day(inputs) -> float:
    return inputs.draw_kwh_th[0] * 96


def test_ac1_default_source_is_byte_identical():
    plain = _build(_coord())
    assert plain.draw_kwh_th == (BOILER_DAILY_DRAW_KWH_TH / 96,) * 96
    # A learned value without enough confidence is still the default source.
    weak = _build(_coord(learned={"kwh_per_day": 3.0, "confidence": 0.0}))
    assert weak == plain


def test_ac2_override_draw_matches_the_formula():
    inputs = _build(_coord(override=3.0))
    expected = 3.0 * COP_REF - LOSS_TH_DAY  # electric in, thermal out
    assert cop_heating(BOILER_AMBIENT_C, DEFAULT_COP_HEATING) == COP_REF
    assert expected == pytest.approx(9.4256)
    assert _day(inputs) == pytest.approx(expected)


def test_ac2_learned_draw_matches_the_formula():
    learned = {"kwh_per_day": 2.0, "confidence": 1.0}
    assert _day(_build(_coord(learned=learned))) == pytest.approx(
        2.0 * COP_REF - LOSS_TH_DAY
    )


def test_ac2_override_wins_over_learned():
    learned = {"kwh_per_day": 2.0, "confidence": 1.0}
    inputs = _build(_coord(override=3.0, learned=learned))
    assert _day(inputs) == pytest.approx(3.0 * COP_REF - LOSS_TH_DAY)


def test_ac2_floor_clamp():
    assert BOILER_DRAW_TH_FLOOR_KWH == 0.5
    assert _day(_build(_coord(override=0.1))) == pytest.approx(0.5)


def test_ac2_cap_clamp():
    assert BOILER_DRAW_TH_CAP_KWH == 12.0
    assert _day(_build(_coord(override=9.0))) == pytest.approx(12.0)


def test_ac3_legionella_steps_and_extra_energy_unchanged():
    # An override chosen so the derived base equals the constant isolates the
    # legionella part: everything else must equal the default build.
    equal = (BOILER_DAILY_DRAW_KWH_TH + LOSS_TH_DAY) / COP_REF
    tracker = LegionellaTracker()
    tracker.last_cycle = NOW - timedelta(days=6)
    default = _build(_coord(tracker=tracker), 192)
    measured = _build(_coord(override=equal, tracker=tracker), 192)
    base = BOILER_DAILY_DRAW_KWH_TH / 96
    # The expected cycle energy is the only legionella part: load on the due-day
    # steps at the planning COP; no element steps and no forced bound.
    due = [i for i, d in enumerate(default.draw_kwh_th) if d != base]
    assert due, "the due day must lie inside the horizon"
    assert sum(default.draw_kwh_th) - base * 192 == pytest.approx(
        BOILER_LEGIONELLA_EXTRA_KWH * COP_REF
    )
    assert default.draw_kwh_th == pytest.approx(
        tuple(base + e for e in default.legionella_expected_kwh)
    )
    assert not default.element_steps
    assert measured.draw_kwh_th == pytest.approx(default.draw_kwh_th)
    assert measured.legionella_by_step is None
    assert default.legionella_by_step is None


def test_ac5_shadow_only_no_new_inputs():
    inputs = _build(_coord(override=3.0))
    assert inputs.legionella_min_c == 60.0
    assert inputs.t_amb_c == (BOILER_AMBIENT_C,) * 96


def test_a_45_minute_own_legionella_run_makes_the_cycle_not_overdue():
    overdue = _build(_coord(), 192)
    tracker = LegionellaTracker()
    start = NOW - timedelta(hours=3)
    temps = [60.5, 61.5, 62.0, 61.5, 61.0, 61.0, 60.5, 60.5, 61.0, 55.0, 50.0, 50.0]
    # 5-minute samples: 45 min above 60 C, then a drop below 60 C
    closed = [
        tracker.observe(start + timedelta(minutes=5 * k), t, 2000.0)
        for k, t in enumerate(temps)
    ]
    closed.append(tracker.observe(start + timedelta(minutes=5 * 13), 50.0, 0.0))
    assert any(closed) and tracker.last_cycle == start
    after = _build(_coord(tracker=tracker), 192)
    # Nothing is forced either way; the recognised run moves the next due day
    # out of the horizon, so no expected cycle energy is planned.
    assert overdue.legionella_by_step is None
    assert after.legionella_by_step is None
    assert sum(after.legionella_expected_kwh) == 0
