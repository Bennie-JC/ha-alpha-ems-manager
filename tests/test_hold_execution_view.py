"""``execution.hold_execution``: a deliberately skipped hold is not a deviation.

Synthetic flows only. Read-only diagnostics (monitoring rule P).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager.const import (
    HOLD_NOT_EXECUTABLE,
    HOLD_NOT_EXECUTED_NO_BENEFIT,
    HOLD_NOT_EXECUTED_WRITE_BUDGET,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    HOLD_LOAD_TOLERANCE_W,
    hold_execution_view,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows

KEYS = {
    "hold_deliberately_not_executed",
    "hold_skip_reason",
    "battery_covers_load_only",
    "hold_deviation",
    "reserve_not_binding",
}
T0 = datetime(2026, 12, 28, 16, 15, tzinfo=UTC)


def _decision(action: str, reason: str | None) -> QuarterDecision:
    return QuarterDecision(
        start=T0,
        action=action,
        power_kw=0.0,
        reason="r",
        purchase_class=None,
        floor_kwh=1.0,
        plan_id="p",
        hold_reason=reason,
    )


SKIP = _decision("self_consume", HOLD_NOT_EXECUTABLE)
NO_BENEFIT = _decision("hold", HOLD_NOT_EXECUTED_NO_BENEFIT)
ADMITTED = _decision("hold", None)
PLAIN = _decision("self_consume", None)


def _view(decision, discharge=0.0, charge=0.0, load=1000.0, imp=0.0):
    return hold_execution_view(decision, discharge, charge, load, imp)


def test_skip_and_load_only_is_no_deviation() -> None:
    # The live case: discharge 1370 W, house 1388 W, ownership none.
    view = _view(SKIP, discharge=1370.0, load=1388.0)
    assert set(view) == KEYS
    assert view == {
        "hold_deliberately_not_executed": True,
        "hold_skip_reason": HOLD_NOT_EXECUTABLE,
        "battery_covers_load_only": True,
        "hold_deviation": False,
        "reserve_not_binding": False,
    }
    assert _view(NO_BENEFIT, discharge=900.0)["hold_deviation"] is False
    assert _view(NO_BENEFIT)["hold_skip_reason"] == HOLD_NOT_EXECUTED_NO_BENEFIT
    budget = _view(_decision("hold", HOLD_NOT_EXECUTED_WRITE_BUDGET), discharge=900.0)
    assert budget["hold_deliberately_not_executed"] is True
    assert budget["hold_deviation"] is False
    assert budget["hold_skip_reason"] == HOLD_NOT_EXECUTED_WRITE_BUDGET


def test_skip_with_discharge_above_load_is_a_deviation() -> None:
    view = _view(SKIP, discharge=1000.0 + HOLD_LOAD_TOLERANCE_W + 1)
    assert view["hold_deliberately_not_executed"] is True
    assert view["battery_covers_load_only"] is False
    assert view["hold_deviation"] is True


def test_skip_with_grid_charge_is_a_deviation() -> None:
    view = _view(SKIP, charge=2000.0, imp=2500.0)
    assert view["battery_covers_load_only"] is False
    assert view["hold_deviation"] is True


def test_tolerance_boundary_is_not_a_deviation() -> None:
    assert (
        _view(SKIP, discharge=1000.0 + HOLD_LOAD_TOLERANCE_W)["hold_deviation"] is False
    )
    # Charging from surplus PV (no grid import) is not a grid charge.
    assert _view(SKIP, charge=3000.0, imp=0.0)["hold_deviation"] is False


def test_admitted_hold_not_skipped_and_moving_is_a_deviation() -> None:
    view = _view(ADMITTED, discharge=3000.0)
    assert view["hold_deliberately_not_executed"] is False
    assert view["hold_skip_reason"] is None
    assert view["hold_deviation"] is True


def test_admitted_hold_not_skipped_and_still_is_no_deviation() -> None:
    view = _view(ADMITTED)
    assert view["battery_covers_load_only"] is True
    assert view["hold_deviation"] is False


@pytest.mark.parametrize("decision", [PLAIN, None])
def test_no_admitted_hold_is_never_a_deviation(decision) -> None:
    view = _view(decision, discharge=5000.0)
    assert view["hold_deviation"] is False
    assert view["hold_deliberately_not_executed"] is False
    assert view["hold_skip_reason"] is None


def test_unknown_flows_never_raise_a_deviation() -> None:
    view = hold_execution_view(SKIP, None, 0.0, 1000.0, 0.0)
    assert view["battery_covers_load_only"] is False
    assert view["hold_deviation"] is False
    assert (
        hold_execution_view(ADMITTED, float("nan"), 0, 1, 0)["hold_deviation"] is False
    )


def test_every_bool_is_reachable_both_ways() -> None:
    seen: dict[str, set] = {k: set() for k in KEYS}
    cases = [
        _view(SKIP, discharge=1000.0),
        _view(SKIP, discharge=5000.0),
        _view(ADMITTED),
        _view(PLAIN),
        hold_execution_view(SKIP, 0.0, 0.0, 1000.0, 0.0, 45, 59.6),
    ]
    for view in cases:
        for key, value in view.items():
            seen[key].add(value)
    for key in KEYS - {"hold_skip_reason"}:
        assert seen[key] == {True, False}, key


def _binding(decision, readback, soc):
    return hold_execution_view(decision, 0.0, 0.0, 1000.0, 0.0, readback, soc)[
        "reserve_not_binding"
    ]


def test_reserve_not_binding_true_for_snapshot_case() -> None:
    """AC-1: hold_not_executable, read-back 45, SoC 59.6."""
    view = hold_execution_view(SKIP, 1370.0, 0.0, 1388.0, 0.0, 45, 59.6)
    assert view["reserve_not_binding"] is True
    # AC-4: the other fields keep their results.
    assert view["hold_deviation"] is False
    assert view["battery_covers_load_only"] is True
    assert view["hold_deliberately_not_executed"] is True


def test_reserve_not_binding_false_when_readback_holds_soc() -> None:
    """AC-2: read-back >= floor(SoC)."""
    assert _binding(SKIP, 59, 59.6) is False
    assert _binding(SKIP, 60, 59.6) is False
    assert _binding(SKIP, 58, 59.6) is True


@pytest.mark.parametrize(
    ("decision", "readback", "soc"),
    [
        (SKIP, None, 59.6),
        (SKIP, 45, None),
        (SKIP, float("nan"), 59.6),
        (SKIP, 45, float("nan")),
        (SKIP, True, 59.6),
        (None, 45, 59.6),
        (PLAIN, 45, 59.6),
        (ADMITTED, 45, 59.6),
        (NO_BENEFIT, 45, 59.6),
    ],
)
def test_reserve_not_binding_false_for_unknown_or_other_cases(
    decision, readback, soc
) -> None:
    """AC-3: unknown input, no admitted hold, or another reason."""
    assert _binding(decision, readback, soc) is False


def test_reserve_not_binding_defaults_keep_old_callers_valid() -> None:
    assert _view(SKIP)["reserve_not_binding"] is False


def _shell(decision, flows, readback=None, soc=None):
    return SimpleNamespace(
        control_report=None,
        display_quarter_decision=lambda: decision,
        read_flows=lambda: flows,
        backup_reserve=SimpleNamespace(fresh_readback_pct=lambda: readback),
        read_soc_percent=lambda: soc,
    )


def test_execution_block_reports_reserve_not_binding() -> None:
    """AC-5: block through a fake coordinator, 45 / 59.6 gives true."""
    block = diagnostics_module._execution_block(_shell(SKIP, None, 45, 59.6))
    assert set(block["hold_execution"]) == KEYS
    assert block["hold_execution"]["reserve_not_binding"] is True
    block = diagnostics_module._execution_block(_shell(SKIP, None, 59, 59.6))
    assert block["hold_execution"]["reserve_not_binding"] is False


def test_execution_block_survives_failing_readers() -> None:
    def boom():
        raise RuntimeError("no source")

    shell = _shell(SKIP, None)
    shell.backup_reserve = SimpleNamespace(fresh_readback_pct=boom)
    shell.read_soc_percent = boom
    block = diagnostics_module._execution_block(shell)
    assert block["hold_execution"]["reserve_not_binding"] is False


def test_execution_block_publishes_hold_execution_from_the_coordinator() -> None:
    """Through the real call site: the block reads decision and flows."""
    flows = SimpleNamespace(
        battery_discharge_w=1370.0,
        battery_charge_w=0.0,
        house_load_w=1388.0,
        grid_import_w=0.0,
    )
    block = diagnostics_module._execution_block(_shell(SKIP, flows))
    assert set(block["hold_execution"]) == KEYS
    assert block["hold_execution"]["hold_deviation"] is False
    assert block["hold_execution"]["hold_deliberately_not_executed"] is True
    flows.battery_discharge_w = 3000.0
    block = diagnostics_module._execution_block(_shell(SKIP, flows))
    assert block["hold_execution"]["hold_deviation"] is True


def test_execution_block_without_sources_publishes_the_stable_keys() -> None:
    block = diagnostics_module._execution_block(SimpleNamespace(control_report=None))
    assert block["hold_execution"] == {
        "hold_deliberately_not_executed": False,
        "hold_skip_reason": None,
        "battery_covers_load_only": False,
        "hold_deviation": False,
        "reserve_not_binding": False,
    }


async def test_rendered_diagnostics_carry_hold_execution(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the real consumer and the real coordinator (lesson 5d2f8705)."""
    coordinator = setup_integration.runtime_data
    flows = [
        PowerFlows(
            battery_discharge_w=1370.0,
            battery_charge_w=0.0,
            house_load_w=1388.0,
            grid_import_w=0.0,
        )
    ]
    monkeypatch.setattr(coordinator, "display_quarter_decision", lambda *a: SKIP)
    monkeypatch.setattr(coordinator, "read_flows", lambda: flows[0])
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["execution"]["hold_execution"]
    assert set(block) == KEYS
    assert block == {
        "hold_deliberately_not_executed": True,
        "hold_skip_reason": HOLD_NOT_EXECUTABLE,
        "battery_covers_load_only": True,
        "hold_deviation": False,
        "reserve_not_binding": False,
    }
    flows[0] = PowerFlows(
        battery_discharge_w=3000.0,
        battery_charge_w=0.0,
        house_load_w=1388.0,
        grid_import_w=0.0,
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["execution"]["hold_execution"]["hold_deviation"] is True
