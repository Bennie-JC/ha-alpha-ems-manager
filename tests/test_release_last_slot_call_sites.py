"""release_last_slot_without_night_charge through the two mirror call sites.

``write_budget_infeasible_steps`` and ``_shadow_write_feasibility`` build the
``AssessConfig`` and call ``holds_from_rows`` themselves; these tests drive both
with the option on and off (AC-3 to AC-6, night fixture of a late-evening hold).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    _shadow_write_feasibility,
    write_budget_infeasible_steps,
)

NOW = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
LAST_SLOT_REASON = "hold_last_slot_reserved"


class _Writer:
    def __init__(self, used: int) -> None:
        self.used = used

    def write_counters(self, _day):
        return self.used, 0, None


def _row(i, action, kw=0.0, **extra):
    return {
        "start": (NOW + timedelta(minutes=15 * i)).isoformat(),
        "action": action,
        "battery_kw": kw,
        **extra,
    }


def _rows(charge=None, day_hold=False):
    """A not-worthy 3-quarter hold, then optionally a charge and a day hold."""
    rows = [_row(i, "hold") for i in range(3)] + [_row(3, "self_consume")]
    if charge is not None:
        rows.append(_row(4, "charge", 5.0, **charge))
    else:
        rows.append(_row(4, "self_consume"))
    if day_hold:
        rows += [_row(5 + i, "hold") for i in range(4)] + [_row(9, "self_consume")]
    return rows


def _coord(option, used):
    config = SimpleNamespace(hold_value_worthy=False)
    if option is not None:
        config.release_last_slot_without_night_charge = option
    return SimpleNamespace(
        config=config,
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
        backup_reserve=_Writer(used),
    )


def _verdicts(option, used, rows):
    """(steps of the infeasible holds, shadow reasons) through both call sites."""
    steps = write_budget_infeasible_steps(_coord(option, used), rows, NOW)
    shadow_coord = _coord(option, used)
    _shadow_write_feasibility(shadow_coord, rows, NOW)
    return steps, shadow_coord.write_feasibility_shadow["infeasible_by_reason"]


GRID = {"import_kw": 5.0, "house_load_kw": 0.5, "pv_kw": 0.0}
PV = {"import_kw": 0.0, "house_load_kw": 0.5, "pv_kw": 6.0}
HELD = (frozenset({0, 1, 2}), {LAST_SLOT_REASON: 1})
RELEASED = (frozenset(), {})


@pytest.mark.parametrize(
    ("option", "used", "rows", "expected"),
    [
        (None, 2, _rows(), HELD),  # option absent: as before
        (False, 2, _rows(), HELD),  # option off: as before
        (True, 2, _rows(), RELEASED),  # AC-3: no charge, no day hold
        (True, 1, _rows(GRID), HELD),  # AC-4: grid-fed charge ahead
        (True, 1, _rows({}), HELD),  # AC-4: unknown import/load/PV counts as grid
        (True, 2, _rows(PV), RELEASED),  # PV-fed charge does not count
        (False, 2, _rows(PV), (frozenset({0, 1, 2}), {"hold_budget_spent": 1})),
        (True, 2, _rows(day_hold=True), HELD),  # AC-5: a day hold is planned
        (False, 2, _rows(day_hold=True), HELD),
    ],
)
def test_both_call_sites_agree_with_the_gate(option, used, rows, expected) -> None:
    steps, reasons = _verdicts(option, used, rows)
    assert (steps, reasons) == expected


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
