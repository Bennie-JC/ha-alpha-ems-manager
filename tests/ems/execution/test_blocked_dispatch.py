"""Dispatch-level refusal on unconfirmed tariffs (second safeguard).

The plans are injected into the selector directly, so the LP block
(``Problem.block_arbitrage``) plays no part: this is the independent check.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import STEERING_EMS_LP
from custom_components.alpha_ems_manager.ems.insight.explain import REASON_KEYS
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems_runner import LiveSelector
from custom_components.alpha_ems_manager.sensor import (
    _ng_reason_attributes,
    _ng_reason_value,
)
from tests.test_ems_live_steering import (
    CHARGING,
    NOW,
    _coord,
    _export_step,
    _outcome,
    _step,
)

REASON = "blocked_unconfirmed_tariffs"
CONFIRMED = TariffAssessment(True)
UNCONFIRMED = TariffAssessment(False, ("missing_energy_tax", "missing_vat"))
EXPORTING = _outcome([_step(0), _export_step(1, 1.0, 0.8), _export_step(2, 1.0, 0.8)])


def _run(outcome, tariffs, **kw):
    selector = LiveSelector()
    out = selector.select(STEERING_EMS_LP, outcome, NOW, tariffs=tariffs, **kw)
    return selector, out


@pytest.mark.parametrize("plan", [CHARGING, EXPORTING], ids=["charge", "export"])
@pytest.mark.parametrize(
    "tariffs",
    [UNCONFIRMED, None, TariffAssessment(False)],
    ids=["named", "none", "bare"],
)
def test_unconfirmed_or_missing_assessment_refuses_every_target(plan, tariffs):
    selector, out = _run(plan, tariffs)
    assert out == ()
    assert selector.own_mode_active
    assert selector.source == ems_runner.SOURCE_OWN
    assert selector.reason == REASON
    assert selector.blocked_reason == REASON


@pytest.mark.parametrize("plan", [CHARGING, EXPORTING], ids=["charge", "export"])
def test_confirmed_assessment_publishes_as_before(plan):
    selector, out = _run(plan, CONFIRMED)
    assert selector.blocked_reason is None
    assert selector.reason != REASON and not selector.own_mode_active
    assert selector.source == "lp" and len(out) == 1


def test_the_refusal_clears_when_the_tariffs_are_confirmed_again():
    selector = LiveSelector()
    selector.select(STEERING_EMS_LP, CHARGING, NOW, tariffs=UNCONFIRMED)
    assert selector.blocked_reason == REASON
    out = selector.select(STEERING_EMS_LP, CHARGING, NOW, tariffs=CONFIRMED)
    assert selector.blocked_reason is None and len(out) == 1


def test_13_12_case_high_soc_empty_rules_date_forced_grid_charge_is_refused():
    # Synthetic: battery ~90 % full (9 of 10 kWh), no tariff rules date, and an
    # LP plan forced to grid-charge. Nothing may be published.
    plan = _outcome([_step(0, 0.5), _step(1, 0.5)])
    assert all(s.soc_kwh >= 9.0 for s in [_with_soc(s, 9.0) for s in plan.plan.steps])
    coord = _coord(STEERING_EMS_LP, plan)
    coord.ems_shadow.tariff_assessment = TariffAssessment(
        False, ("missing_energy_tax",)
    )
    out = asyncio.run(coord._async_live_targets(NOW, SimpleNamespace()))
    assert out == ()
    assert coord.ems_live.reason == REASON and coord.ems_live.own_mode_active


def _with_soc(step, soc):
    from dataclasses import replace

    return replace(step, soc_kwh=soc)


def test_hook_without_a_stored_assessment_fails_closed():
    coord = _coord(STEERING_EMS_LP, CHARGING)  # ems_shadow has no assessment yet
    out = asyncio.run(coord._async_live_targets(NOW, SimpleNamespace()))
    assert out == () and coord.ems_live.reason == REASON


def test_hook_with_a_confirmed_assessment_publishes():
    coord = _coord(STEERING_EMS_LP, CHARGING)
    coord.ems_shadow.tariff_assessment = CONFIRMED
    out = asyncio.run(coord._async_live_targets(NOW, SimpleNamespace()))
    assert len(out) == 1 and coord.ems_live.source == "lp"


def test_reason_is_published_by_the_decision_reason_sensor():
    assert REASON in REASON_KEYS
    selector, _ = _run(CHARGING, UNCONFIRMED)
    coord = SimpleNamespace(ems_live=selector, insight=None)
    assert _ng_reason_value(coord) == REASON
    attrs = _ng_reason_attributes(coord)
    assert attrs["missing"] == ["missing_energy_tax", "missing_vat"]
    selector.select(STEERING_EMS_LP, CHARGING, NOW, tariffs=CONFIRMED)
    assert _ng_reason_value(coord) is None


def test_the_selector_never_recomputes_the_assessment():
    import inspect

    src = inspect.getsource(LiveSelector)
    assert "assess_tariffs" not in src
