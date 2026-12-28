"""Option ``planned_action_follows_model`` (#4797): label agrees with the number.

Mode: off by default (option planned_action_follows_model). A hold the plan view
models as self-consumption with a discharge carries the modelled kWh as planned
number; with the option on its ``planned_action`` is ``self_consume`` too. The
tests run the real recording block of ``ShadowRunner.async_run``.
"""

from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_HOLD,
    ACTION_SELF_CONSUME,
)
from custom_components.alpha_ems_manager.ems.planner import loop as loop_mod

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view


@pytest.fixture(autouse=True)
def _only_plan(monkeypatch):
    monkeypatch.setattr(loop_mod, "_detect_events", lambda last, inputs: [])


def _run(monkeypatch, *, option, modelled, now=NOW, writes=None):
    """Run the real recording block with a hold row; return the coordinator."""
    coord = _coordinator(_lp_solver, writes)
    if option is not None:
        coord.config.planned_action_follows_model = option
    row = SimpleNamespace(
        action=ACTION_HOLD, grid_export_target_kwh=0.0, battery_kwh=0.0
    )
    # The stub plan of the shared runner fixtures has no executable rows: the
    # translation yields one hold row, the rest of the block runs for real.
    monkeypatch.setattr(ems_runner, "plan_to_quarter_rows", lambda *a, **k: [row])
    monkeypatch.setattr(
        ems_runner.ShadowRunner,
        "_modelled_self_consume_kwh",
        lambda self, c, action: modelled if action == ACTION_HOLD else None,
    )
    asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))
    return coord


def _record(monkeypatch, *, option, modelled, now=NOW):
    """Run the real recording block with a hold row; return (action, kwh)."""
    coord = _run(monkeypatch, option=option, modelled=modelled, now=now)
    record = coord.ems_shadow.plan_execution._planned[ems_runner._quarter_floor(now)]
    return record.action, record.battery_kwh


@pytest.mark.parametrize("modelled", [-0.40, -0.35])
def test_modelled_hold_is_self_consume_with_the_option_on(monkeypatch, modelled):
    """28-12 16:00 / 16:15 UTC shape: label and number agree."""
    assert _record(monkeypatch, option=True, modelled=modelled) == (
        ACTION_SELF_CONSUME,
        pytest.approx(modelled),
    )


@pytest.mark.parametrize("option", [None, False])
def test_modelled_hold_keeps_the_hold_label_when_off_or_absent(monkeypatch, option):
    assert _record(monkeypatch, option=option, modelled=-0.40) == (
        ACTION_HOLD,
        pytest.approx(-0.40),
    )


@pytest.mark.parametrize("option", [None, False, True])
def test_genuine_hold_stays_hold_with_zero_number(monkeypatch, option):
    action, kwh = _record(monkeypatch, option=option, modelled=None)
    assert action == ACTION_HOLD
    assert kwh == pytest.approx(0.0, abs=1e-9)


def test_option_default_is_off_and_plumbed():
    assert const.DEFAULT_PLANNED_ACTION_FOLLOWS_MODEL is False
    assert const.CONF_PLANNED_ACTION_FOLLOWS_MODEL == "planned_action_follows_model"
    fields = {f.name: f for f in dataclasses.fields(SourceConfig)}
    assert fields["planned_action_follows_model"].default is False
