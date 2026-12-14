"""Airco planning needs a real indoor reading: no invented start temperature."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.ems.planner.compare import (
    FIRST_ACTION_TOLERANCE_KWH,
)

from .test_ems_bridge_airco import LEARNED, OPTS, _coord, _snap

IN_OPTS = {**OPTS, "airco_indoor_temperature_entity": "sensor.in"}


def _c(states, thermal=None):
    c = _coord(states, indoor=False)
    if thermal is not None:
        c.ems_learned = SimpleNamespace(thermal=thermal)
    return c


@pytest.mark.parametrize("state", ["unavailable", "unknown", "abc", None])
def test_indoor_unreadable_gives_no_airco(state):
    states = {"sensor.out": ("10.0", {})}
    if state is not None:
        states["sensor.in"] = (state, {})
    c = _c(states, LEARNED)
    assert r.airco_from_options(c, IN_OPTS) is None
    assert r.airco_planning_state(c, IN_OPTS) == "no_indoor_signal"
    # No indoor entity configured at all.
    assert r.airco_from_options(c, OPTS) is None


def test_indoor_unreadable_no_load_in_problem():
    c = _c({"sensor.out": ("10.0", {})}, LEARNED)
    res = b.build_problem_inputs(_snap(airco=r.airco_from_options(c, IN_OPTS)))
    assert res.inputs.problem.loads == ()


def test_both_readings_unchanged():
    c = _c({"sensor.out": ("10.0", {}), "sensor.in": ("21.5", {})})
    a = r.airco_from_options(c, IN_OPTS)
    assert a.start_temp_c == 21.5 and a.t_out_c[0] == 10.0
    assert r.airco_planning_state(c, IN_OPTS) == "active"


def test_planning_states():
    c = _c({"sensor.in": ("21.0", {})})
    assert r.airco_planning_state(c, {}) == "off"
    assert r.airco_planning_state(c, IN_OPTS) == "no_outdoor_signal"


def test_default_start_constant_removed():
    assert not hasattr(const, "AIRCO_DEFAULT_START_TEMP_C")


def test_no_indoor_logs_once_without_entity_id(caplog, monkeypatch):
    monkeypatch.setattr(r, "_airco_no_indoor_logged", False)
    c = _c({"sensor.out": ("10.0", {})})
    with caplog.at_level(logging.INFO, logger=r.__name__):
        assert r.airco_from_options(c, IN_OPTS) is None
        assert r.airco_from_options(c, IN_OPTS) is None
    msgs = [m.getMessage() for m in caplog.records if m.levelno == logging.INFO]
    assert len(msgs) == 1 and "sensor." not in msgs[0]


def _first_actions(res):
    raw = build_and_solve(res.inputs.problem)
    assert raw.status == "Optimal"
    return raw


def test_lp_without_indoor_matches_airco_off_plan():
    c = _c({"sensor.out": ("10.0", {})}, LEARNED)
    airco = r.airco_from_options(c, IN_OPTS)
    with_missing = b.build_problem_inputs(_snap(airco=airco))
    off = b.build_problem_inputs(_snap())
    raw_a, raw_o = _first_actions(with_missing), _first_actions(off)
    assert with_missing.inputs.problem.loads == ()
    for key in ("import_kwh", "charge_ac_kwh"):
        diff = abs(getattr(raw_a, key) - getattr(raw_o, key))
        assert diff.max() <= FIRST_ACTION_TOLERANCE_KWH
