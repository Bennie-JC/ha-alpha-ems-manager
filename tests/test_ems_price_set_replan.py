"""A refresh that publishes prices for forecast-filled quarters replans (price_set)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest

from custom_components.alpha_ems_manager.ems.planner.loop import PlannerLoop
from custom_components.alpha_ems_manager.ems_bridge import OK, build_problem_inputs

from .test_ems_price_fill import (
    _snap,
    _view_with_supplier,
    _with_market,
)
from .test_ems_shadow_runner import NOW, no_registry_cache  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_registry_cache")

N, K = 20, 96


def _inputs(view):
    result = build_problem_inputs(_snap(view))
    assert result.reason == OK
    return result.inputs


def _loop() -> PlannerLoop:
    return PlannerLoop(lambda problem, limit: "PLAN", 10.0, lambda: 0.0, lambda: True)


def test_published_quarters_change_the_price_set_and_trigger_price_set():
    forecast = _inputs(_view_with_supplier(N))
    published = _inputs(_with_market(_view_with_supplier(N), N, K))
    assert forecast.price_set_id != published.price_set_id
    loop = _loop()
    assert loop.step(NOW, forecast).trigger == "initial"
    out = loop.step(NOW + timedelta(seconds=70), published)
    assert (out.status, out.trigger) == ("ok", "price_set")


def test_the_replan_waits_for_the_debounce_and_fires_once():
    forecast = _inputs(_view_with_supplier(N))
    published = _inputs(_with_market(_view_with_supplier(N), N, K))
    loop = _loop()
    loop.step(NOW, forecast)
    early = loop.step(NOW + timedelta(seconds=20), published)
    assert (early.status, early.retry_after_s) == ("idle", pytest.approx(40.0))
    fired = loop.step(NOW + timedelta(seconds=61), published)
    assert (fired.status, fired.trigger) == ("ok", "price_set")
    assert loop.step(NOW + timedelta(seconds=122), published).status == "idle"


def test_an_unchanged_price_set_does_not_replan():
    view = _with_market(_view_with_supplier(N), N, K)
    loop = _loop()
    loop.step(NOW, _inputs(view))
    again = _inputs(dataclasses.replace(view))
    assert loop.step(NOW + timedelta(seconds=70), again).status == "idle"
