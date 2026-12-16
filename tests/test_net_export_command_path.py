"""Issue #2518: an admitted export quarter yields a command, and the gate refusal.

Root cause: the quarter decision of a net-export row carries the action ``export``
(``ACTION_EXPORT``), and ``control._DECISION_CARRIES`` named only ``charge`` and
``discharge``. ``align_with_decision`` therefore dropped the export intent
(``control.py``, ``_DECISION_CARRIES`` lookup) and the refresh ended in
``safety.inhibit_reason: nothing_to_command``. The gate is not involved, so the
regression runs for both gate states.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    ACTION_DISCHARGE,
    CONTROL_MODE_ACTIVE,
    CONTROL_MODE_OFF,
    CONTROL_MODE_SHADOW,
    CONTROL_MODE_TRIAL,
    EXECUTION_INTENT_NET_EXPORT,
    EXPORT_REFUSE_MIN_SOC,
    EXPORT_REFUSE_RESERVE_FLOOR,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.ems.execution.export_gate import (
    GATE_OPEN_REASON,
    gate_block_reason,
)
from custom_components.alpha_ems_manager.execution import quarter_intent_for
from custom_components.alpha_ems_manager.safety import authorize_export
from tests.test_beta27_live_export import MODE1_GATE_REASONS, authorised, startable
from tests.test_beta27_quarter_execution import quarter_at

NOW = datetime(2026, 12, 16, 15, 5, tzinfo=UTC)

#: (policy floor, write floor) per emergency-reserve state. The policy floor is
#: deliberately different from the floor the writer uses (lesson 9f4c9193).
RESERVE_STATES = {
    "off": (15.0, 12.0),
    "on_not_raised": (15.0, 12.0),
    "on_raised": (15.0, 30.0),
}
reserve_state = pytest.mark.parametrize(
    ("policy_floor", "write_floor"), RESERVE_STATES.values(), ids=RESERVE_STATES
)


def export_decision() -> QuarterDecision:
    return QuarterDecision(
        start=NOW.replace(minute=0),
        action="export",
        power_kw=9.988,
        reason=None,
        purchase_class=None,
        floor_kwh=1.0,
        plan_id="plan-1",
    )


def open_export_quarter_intent(*, gated_open: bool, write_floor: float):
    quarter = quarter_at(
        15, 0, intent=EXECUTION_INTENT_NET_EXPORT, battery=2.5, export=2.0
    )
    return quarter_intent_for(
        quarter,
        battery_power_kw=10.0,
        floor_soc_percent=write_floor,
        ceiling_soc_percent=100.0,
        horizon_minutes=15,
        target_day=NOW.date(),
        start_index=60,
        built_at=NOW,
        gated_open=gated_open,
    )


@pytest.mark.parametrize("gated_open", [True, False], ids=["gate_open", "gate_closed"])
@reserve_state
def test_an_admitted_export_quarter_keeps_its_intent_beside_its_decision(
    gated_open: bool, policy_floor: float, write_floor: float
) -> None:
    """AC-1/AC-2: resolve the intent as the refresh does, for both gate states."""
    intent = open_export_quarter_intent(gated_open=gated_open, write_floor=write_floor)
    assert intent is not None and intent.action == ACTION_DISCHARGE
    assert intent.floor_soc_percent == write_floor != policy_floor

    stub = SimpleNamespace(
        current_quarter_decision=lambda now: export_decision(),
        _recovery_quarter_open=lambda now: False,
    )
    resolved = AlphaEmsCoordinator._resolve_intent(
        stub, intent, plan=None, now=NOW, stage_b_holds_the_run=True
    )

    assert resolved is not None, "nothing_to_command"
    assert resolved.action == ACTION_DISCHARGE
    assert resolved.floor_soc_percent == write_floor


# -- the gate predicate ------------------------------------------------------


@pytest.mark.parametrize("reason", [None, GATE_OPEN_REASON, ""])
def test_gate_block_reason_is_none_without_a_closing_reason(reason) -> None:
    assert gate_block_reason(reason) is None


@pytest.mark.parametrize(
    "reason", [r for r in MODE1_GATE_REASONS if r != "open"] + ["future_reason"]
)
def test_gate_block_reason_returns_any_other_reason_unchanged(reason: str) -> None:
    assert gate_block_reason(reason) == reason


# -- authorize_export --------------------------------------------------------


@pytest.mark.parametrize(
    "reason", [r for r in MODE1_GATE_REASONS if r != "open"] + ["future_reason"]
)
@pytest.mark.parametrize("build", [authorised, startable])
def test_a_closed_gate_refuses_with_its_own_reason(build, reason: str) -> None:
    verdict = authorize_export(build(extended_gate_reason=reason))

    assert not verdict.safe
    assert verdict.inhibit_reason == reason


@pytest.mark.parametrize("reason", [None, "open"])
def test_an_open_or_absent_gate_changes_nothing(reason) -> None:
    assert authorize_export(authorised(extended_gate_reason=reason)).safe


def test_the_gate_is_checked_right_after_the_option() -> None:
    off = authorize_export(
        authorised(allow_battery_export=False, extended_gate_reason="not_recognised")
    )
    assert off.inhibit_reason == "battery_export_not_allowed"

    # The gate wins over every later refusal (quarter not open, headroom, ...).
    later = authorize_export(
        authorised(
            extended_gate_reason="not_recognised",
            quarter_open=False,
            reserve_headroom_kwh=0.0,
        )
    )
    assert later.inhibit_reason == "not_recognised"
    assert [name for name, _ok in later.checks][-2:] == [
        "battery_export_not_allowed",
        "not_recognised",
    ]


@reserve_state
def test_floor_and_headroom_refusals_still_apply_with_an_open_gate(
    policy_floor: float, write_floor: float
) -> None:
    """The per-quarter floor checks use the write floor, not the policy floor."""
    below = authorize_export(
        authorised(
            extended_gate_reason="open",
            configured_min_soc_percent=write_floor,
            soc_percent=write_floor - 1.0,
        )
    )
    assert below.inhibit_reason == EXPORT_REFUSE_MIN_SOC
    above = authorize_export(
        authorised(
            extended_gate_reason="open",
            configured_min_soc_percent=write_floor,
            soc_percent=policy_floor + 20.0,
        )
    )
    assert above.safe
    exhausted = authorize_export(
        authorised(extended_gate_reason="open", reserve_headroom_kwh=0.0)
    )
    assert exhausted.inhibit_reason == EXPORT_REFUSE_RESERVE_FLOOR


# -- wiring: _export_verdict -------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (CONTROL_MODE_ACTIVE, "not_recognised"),
        (CONTROL_MODE_SHADOW, None),
        (CONTROL_MODE_TRIAL, None),
        (CONTROL_MODE_OFF, None),
    ],
)
def test_export_verdict_passes_the_gate_reason_in_active_mode_only(
    mode: str, expected, monkeypatch
) -> None:
    captured = []
    monkeypatch.setattr(
        coordinator_module,
        "authorize_export",
        lambda request: captured.append(request) or "verdict",
    )
    quarter = quarter_at(15, 0, intent=EXECUTION_INTENT_NET_EXPORT)
    stub = SimpleNamespace(
        _quarter=quarter,
        _quarter_progress=lambda now: None,
        battery_plan=None,
        config=SimpleNamespace(allow_battery_export=True),
        _execution_identity=lambda: None,
        _coherence=None,
        _live_kw=lambda: None,
        control_mode=mode,
        _mode1_gate_reason="not_recognised",
    )
    context = MagicMock()
    context.missing_entities = ()
    context.unavailable_entities = ()

    result = AlphaEmsCoordinator._export_verdict(stub, None, context, NOW)

    assert result == "verdict"
    assert captured[0].extended_gate_reason == expected
