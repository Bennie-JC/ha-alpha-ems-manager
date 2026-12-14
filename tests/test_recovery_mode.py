"""Recovery-mode resolver: fixed table on the level, source passed through."""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel
from custom_components.alpha_ems_manager.ems.reserve_model import (
    RecoveryMode,
    RecoveryModeInfo,
    resolve_recovery_mode,
)
from custom_components.alpha_ems_manager.ems.reserve_model import recovery_mode
from custom_components.alpha_ems_manager.ems.reserve_model.snapshot import (
    EmergencyState,
)

EXPECTED = {
    RiskLevel.NORMAL: RecoveryMode.NORMAL,
    RiskLevel.WINTER: RecoveryMode.NORMAL,
    RiskLevel.ELEVATED: RecoveryMode.ELEVATED_RISK,
    RiskLevel.STORM: RecoveryMode.ELEVATED_RISK,
    RiskLevel.ANNOUNCED: RecoveryMode.OUTAGE_IMMINENT,
}
SOURCES = ["forecast", "fallback_held", "feed_lost", "", None]


def _active_level(
    state: EmergencyState, base: RiskLevel, raised: RiskLevel
) -> RiskLevel:
    """Higher level wins when the reserve is raised (lesson 7f243f0f)."""
    if state is EmergencyState.ON_RAISED:
        return max(base, raised)
    return base


def test_table_has_one_entry_per_level():
    assert set(recovery_mode.RECOVERY_MODE_BY_LEVEL) == set(RiskLevel)


@pytest.mark.parametrize("level", list(RiskLevel))
@pytest.mark.parametrize("source", SOURCES)
def test_level_maps_to_mode_and_source_unchanged(level, source):
    info = resolve_recovery_mode(level, source)
    assert info == RecoveryModeInfo(EXPECTED[level], level, source)
    assert info.source is source


@pytest.mark.parametrize("level", list(RiskLevel))
def test_source_never_changes_mode(level):
    modes = {resolve_recovery_mode(level, s).mode for s in SOURCES}
    assert len(modes) == 1


@pytest.mark.parametrize("source", SOURCES)
def test_none_level_returns_none(source):
    assert resolve_recovery_mode(None, source) is None


@pytest.mark.parametrize("state", list(EmergencyState))
@pytest.mark.parametrize("base", list(RiskLevel))
@pytest.mark.parametrize("raised", list(RiskLevel))
def test_reserve_states_higher_level_wins(state, base, raised):
    level = _active_level(state, base, raised)
    info = resolve_recovery_mode(level, "fallback_held")
    if state is EmergencyState.ON_RAISED:
        assert info.level == max(base, raised)
    else:
        assert info.level == base
    assert info.mode == EXPECTED[info.level]


def test_module_imports_nothing_from_homeassistant():
    text = Path(recovery_mode.__file__).read_text()
    assert "homeassistant" not in text
