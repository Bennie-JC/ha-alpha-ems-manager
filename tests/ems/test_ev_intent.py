"""EV charger limit intent: pure, clamped, no flapping."""

from __future__ import annotations

import ast
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.execution import ev
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent, ev_intent

T0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
KW = {"min_kw": 1.4, "max_kw": 11.0, "min_dwell_minutes": 5.0}


def test_below_minimum_is_off() -> None:
    out = ev_intent(1.0, None, now=T0, **KW)
    assert out == EvIntent(False, 0.0, 0.0, T0)


def test_above_maximum_is_clamped() -> None:
    out = ev_intent(20.0, None, now=T0, **KW)
    assert out.on and out.limit_w == 11000.0
    assert out.limit_a == pytest.approx(11000.0 / 690.0)


def test_plan_in_range_is_passed_through() -> None:
    assert ev_intent(5.0, None, now=T0, **KW).limit_w == 5000.0


def test_no_change_inside_dwell() -> None:
    prev = ev_intent(5.0, None, now=T0, **KW)
    for plan in (0.0, 11.0, 2.0, 30.0):
        out = ev_intent(plan, prev, now=T0 + timedelta(minutes=4), **KW)
        assert out is prev


def test_change_after_dwell() -> None:
    prev = ev_intent(5.0, None, now=T0, **KW)
    out = ev_intent(8.0, prev, now=T0 + timedelta(minutes=5), **KW)
    assert out.limit_w == 8000.0 and out.since == T0 + timedelta(minutes=5)
    off = ev_intent(0.5, out, now=T0 + timedelta(minutes=20), **KW)
    assert not off.on


def test_small_change_is_ignored_by_hysteresis() -> None:
    prev = ev_intent(5.0, None, now=T0, **KW)
    out = ev_intent(5.05, prev, now=T0 + timedelta(hours=1), **KW)
    assert out is prev


def test_invalid_limits_raise() -> None:
    with pytest.raises(ValueError, match="charger limits"):
        ev_intent(1.0, None, now=T0, min_kw=5.0, max_kw=2.0)


def test_deterministic_for_100_seeds() -> None:
    for seed in range(100):
        rng = random.Random(seed)
        plan = rng.uniform(-1.0, 20.0)
        prev = ev_intent(rng.uniform(0.0, 12.0), None, now=T0, **KW)
        now = T0 + timedelta(minutes=rng.uniform(0, 30))
        a = ev_intent(plan, prev, now=now, **KW)
        b = ev_intent(plan, prev, now=now, **KW)
        assert a == b
        assert not a.on or KW["min_kw"] * 1000 <= a.limit_w <= KW["max_kw"] * 1000


def test_module_has_no_ha_or_service_names() -> None:
    tree = ast.parse(Path(ev.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.alias):
            names.update(node.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            names.update((node.module or "").split("."))
    assert not names & {"hass", "services", "async_call", "homeassistant"}
