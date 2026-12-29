"""The dispatch read-back mismatch record is passive (#4859).

Mode: shadow. On the same synthetic night problem the battery charge, discharge
and hold rows and the reserve are identical whether the recorder runs or is
replaced by a no-op, and a recorded mismatch changes neither the result nor the
failure value of the read-back.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def _plan():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def _fire(coord) -> bool:
    """Run one failing field read-back (cutoff reads back wrong)."""
    snap = SimpleNamespace(
        dispatch_selected_mode=2,
        dispatch_setpoint_kw=-3.0,
        dispatch_cutoff_percent=90.0,
        dispatch_duration_minutes=20.0,
        dispatch_pv_enabled=None,
    )
    steps = ()
    coord._expected_dispatch_fields = lambda _s: {
        "mode": 2,
        "power": -3.0,
        "cutoff": 40.0,
        "duration": 20.0,
    }
    orig = coord_mod.read_snapshot
    coord_mod.read_snapshot = lambda *a, **k: snap
    try:
        return coord._staged_write_landed(
            const.EXECUTION_VERIFY_DISPATCH_FIELDS, steps
        )
    finally:
        coord_mod.read_snapshot = orig


def _coord():
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = None
    coord._schedule_options = None
    coord._send_failure = None
    return coord


def test_night_plan_and_reserve_identical_with_and_without_the_recorder(
    monkeypatch,
) -> None:
    recorded = _coord()
    assert _fire(recorded) is False
    assert recorded.readback_mismatch_counts == {"cutoff": 1}
    with_record = _plan()

    silent = _coord()
    monkeypatch.setattr(
        coord_mod.AlphaEmsCoordinator, "_record_readback_mismatch", lambda *a: None
    )
    assert _fire(silent) is False
    assert silent.readback_mismatches == []
    without = _plan()

    assert float(with_record.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(with_record.charge_ac_kwh, without.charge_ac_kwh)
    assert np.array_equal(with_record.discharge_ac_kwh, without.discharge_ac_kwh)
    assert np.array_equal(with_record.soc_kwh, without.soc_kwh)
    assert with_record.emergency_floor_kwh == without.emergency_floor_kwh
    assert with_record.physical_floor_kwh == without.physical_floor_kwh
    assert recorded._send_failure == silent._send_failure
    assert recorded._send_failure == coord_mod.BLOCK_READBACK_MISMATCH
