"""EV inputs bridge: options and charger state to an EvCharger (pure)."""

from __future__ import annotations

import ast
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.planner import ev_inputs
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    departure_step,
    ev_spec_from_state,
)

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
OPTS = {
    "ev_planning_enabled": True,
    "ev_departure_time": "17:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def test_option_keys_match_const_names():
    src = (Path(ev_inputs.__file__).parents[2] / "const.py").read_text()
    for key in (
        ev_inputs.KEY_ENABLED,
        ev_inputs.KEY_DEPARTURE,
        ev_inputs.KEY_REQUIRED_KWH,
        ev_inputs.KEY_POWER_MIN_W,
        ev_inputs.KEY_POWER_MAX_W,
    ):
        assert f'= "{key}"' in src


def test_disabled_gives_no_ev():
    r = ev_spec_from_state({**OPTS, "ev_planning_enabled": False}, EvState(True), NOW)
    assert (r.spec, r.reason) == (None, "disabled")
    assert ev_spec_from_state({}, EvState(True), NOW).reason == "disabled"


def test_unknown_state_is_no_ev_not_zero():
    for state in (None, EvState(None)):
        r = ev_spec_from_state(OPTS, state, NOW)
        assert (r.spec, r.reason) == (None, "state_unknown")


def test_not_connected():
    r = ev_spec_from_state(OPTS, EvState(False), NOW)
    assert (r.spec, r.reason) == (None, "not_connected")


def test_connected_uses_option_values():
    r = ev_spec_from_state(OPTS, EvState(True), NOW)
    assert r.reason is None
    s = r.spec
    assert s.plugged_in and s.required_kwh == 10.0
    assert (s.power_min_kw, s.power_max_kw) == (1.4, 7.0)
    # 10:07 -> quarter 10:00; 17:00 is 28 quarters later.
    assert s.departure_step == 28 and s.steps == 96


def test_invalid_options_are_unknown_not_an_error():
    for bad in ({"ev_departure_time": "x"}, {"ev_required_energy_kwh": None}):
        r = ev_spec_from_state({**OPTS, **bad}, EvState(True), NOW)
        assert (r.spec, r.reason) == (None, "state_unknown")


def test_departure_before_now_resolves_to_tomorrow():
    # 10:00 quarter -> 07:00 next day is 21 h = 84 quarters
    assert departure_step(NOW, time(7, 0), 200) == 84


def test_departure_across_dst_change():
    # 2027-03-27 20:00 CET, clocks go forward on the 28th: 07:00 CEST next day
    # is 10 real hours away, not 11.
    now = datetime(2027, 3, 27, 20, 0, tzinfo=TZ)
    assert departure_step(now, time(7, 0), 200) == 10 * 4
    # Autumn: 2027-10-30 20:00 CEST, 07:00 CET next day is 12 real hours.
    now = datetime(2027, 10, 30, 20, 0, tzinfo=TZ)
    assert departure_step(now, time(7, 0), 200) == 12 * 4


def test_departure_is_clamped_to_the_horizon():
    r = ev_spec_from_state(
        {**OPTS, "ev_departure_time": "09:00:00"}, EvState(True), NOW, steps=48
    )
    assert r.spec.departure_step == 48


def test_required_above_reachable_is_capped_not_an_error():
    opts = {**OPTS, "ev_required_energy_kwh": 100.0}
    r = ev_spec_from_state(opts, EvState(True), NOW)
    assert r.reason == "capped" and r.spec is not None
    assert r.spec.target_kwh == r.spec.reachable_kwh < 100.0


def test_module_imports_no_homeassistant():
    tree = ast.parse(Path(ev_inputs.__file__).read_text())
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        assert not any(n.startswith("homeassistant") for n in names)
