"""Native-mode reporting: ``native`` instead of ``hold`` while the LP does not steer.

Synthetic data only; the writer clock is fixed (no real time).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.backup_reserve import (
    BackupReserveWriter,
    reserve_holds_soc,
)
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    DecisionExplanation,
    explain_held_at_reserve,
)

NOW = 1_000.0


def _writer(readback: float | None, age_s: float = 0.0) -> BackupReserveWriter:
    w = BackupReserveWriter()
    w._now = NOW
    if readback is not None:
        w.readback_pct = readback
        w._readback_at = NOW - age_s
    return w


def _coord(
    writer,
    soc,
    *,
    own_mode=True,
    reason="plan_missing",
    stored=None,
    discharge_kw=0.8,
):
    return SimpleNamespace(
        ems_live=SimpleNamespace(
            own_mode_active=own_mode, reason=reason, blocked_reason=None
        ),
        backup_reserve=writer,
        read_soc_percent=lambda: soc,
        decision_explanation=stored,
        hass=SimpleNamespace(config=SimpleNamespace(language="en")),
        battery_discharge_kw=discharge_kw,
    )


@pytest.mark.parametrize(
    ("readback", "age", "soc", "expected"),
    [
        (60.0, 0.0, 50.0, True),
        (50.0, 0.0, 50.0, True),
        (49.6, 0.0, 50.0, True),  # rounds to 50
        (40.0, 0.0, 50.0, False),
        (46.0, 0.0, 46.0, True),
        (46.0, 0.0, 46.4, True),  # floor(46.4) == 46
        (46.0, 0.0, 46.99, True),
        (45.0, 0.0, 46.4, False),
        (47.0, 0.0, 46.4, True),
        (60.0, 10_000.0, 50.0, None),  # stale
        (None, 0.0, 50.0, None),  # absent
        (60.0, 0.0, None, None),  # unknown SoC
    ],
)
def test_helper(readback, age, soc, expected) -> None:
    assert reserve_holds_soc(_writer(readback, age), soc) is expected


def test_helper_without_writer() -> None:
    assert reserve_holds_soc(None, 50.0) is None


def test_helper_ignores_financial_target() -> None:
    w = _writer(None)
    w.target_pct = 90
    w.financial_target = 90
    assert reserve_holds_soc(w, 50.0) is None


@pytest.mark.parametrize("discharge_kw", [0.31, 0.8, 4.7])
@pytest.mark.parametrize("reason", ["plan_missing", "modelled_prices_only", "own"])
def test_native_when_reserve_released(reason, discharge_kw) -> None:
    # The 22-12 scenarios: the battery really discharges (> 0.3 kW) while the
    # reserve is released (read-back 40 below SoC 55); the sensor must not
    # claim "hold" whatever the discharge power is.
    c = _coord(_writer(40.0), 55.0, reason=reason, discharge_kw=discharge_kw)
    assert c.battery_discharge_kw > 0.3
    assert s._ng_next_action_value(c) == "native"
    assert s._ng_reason_value(c) == "lp_not_steering"
    assert s._ng_reason_attributes(c)["reserve_held"] is False
    assert s._ng_reason_attributes(c)["fallback_reason"] == reason


def test_native_without_fresh_readback() -> None:
    c = _coord(_writer(80.0, age_s=10_000.0), 55.0)
    assert s._ng_next_action_value(c) == "native"
    assert s._ng_reason_attributes(c)["reserve_held"] is None


def test_hold_with_fresh_readback_at_soc() -> None:
    c = _coord(_writer(55.0), 55.0)
    assert s._ng_next_action_value(c) == "hold"
    assert s._ng_reason_attributes(c)["reserve_held"] is True
    assert s._decision_explanation(c).held_at_reserve is True


def test_hold_when_readback_is_floor_of_soc() -> None:
    c = _coord(_writer(46.0), 46.4)
    assert s._ng_next_action_value(c) == "hold"
    assert s._ng_reason_attributes(c)["reserve_held"] is True


def test_native_when_readback_below_floor_of_soc() -> None:
    c = _coord(_writer(45.0), 46.4)
    assert s._ng_next_action_value(c) == "native"
    assert s._ng_reason_attributes(c)["reserve_held"] is False


def test_explanation_ignores_stale_held_text() -> None:
    stale = explain_held_at_reserve()
    c = _coord(_writer(40.0), 55.0, stored=stale)
    found = s._decision_explanation(c)
    assert isinstance(found, DecisionExplanation)
    assert found.action == "native"
    assert found.held_at_reserve is False
    assert "own mode" in found.text_en
    assert "held" not in found.text_en
    assert "eigen modus" in found.text_nl
    assert s._ng_decision_explanation_value(c) == found.text_en


def test_steering_path_unchanged() -> None:
    stored = explain_held_at_reserve()
    c = _coord(_writer(60.0), 55.0, own_mode=False, stored=stored)
    assert s._decision_explanation(c) is stored
    assert s._ng_reason_value(c) != "lp_not_steering"
