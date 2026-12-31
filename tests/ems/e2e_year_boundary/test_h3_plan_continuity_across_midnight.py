"""H3 year-boundary proof: plan and dispatch stay continuous across midnight.

H3 is defined by this test. No earlier definition of H3 is traceable in the history
(the checklist and this directory only name it from beta.118 on), so none is
recovered here.

One uninterrupted run (no ``restart_ha``) from 23:00 on 31-12 to 00:45 on 1-1, eight
rounds, on the P-2226 harness with synthetic inputs. In every round:

* the plan is available, carries no unavailable reason and has an action;
* the dispatch the inverter holds agrees with the plan: a charge or discharge
  quarter is a ``dispatch`` with the matching sign, every other action (hold,
  self_consume) leaves the inverter out of dispatch;
* no register is written twice with different values within the round.

Sign conventions (read from the code): ``sensor.alpha_ems_planned_battery_power`` is
positive into the battery (docs/en/entities.md); the dispatch power register is
signed the other way, negative charges and positive discharges
(``alphaess_device.py``, register 0x0881).
"""

from __future__ import annotations

import datetime as dt

from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
)

from . import harness as h

FIRST = dt.datetime(2026, 12, 31, 23, 0, tzinfo=h.AMS)
ROUNDS = 8  # 23:00 .. 00:45


def _check_round(record, renewed: frozenset[str] = frozenset()) -> None:
    """``renewed``: registers the execution tick legitimately rewrites in a round."""
    where = record.local.strftime("%d-%m %H:%M")
    assert record.plan_available is True, f"{where}: plan unavailable"
    assert record.plan_reason is None, f"{where}: reason {record.plan_reason}"
    assert record.plan_action is not None, f"{where}: no plan action"
    if record.plan_action == ACTION_CHARGE:
        assert record.plan_power_kw is not None and record.plan_power_kw > 0, where
        assert record.dispatch_mode == "dispatch", where
        assert record.dispatch_power_kw < 0, f"{where}: charge must be negative"
    elif record.plan_action in (ACTION_DISCHARGE, ECONOMIC_ACTION_EXPORT):
        # a sale to the grid is planned as ``export`` and dispatched as a discharge
        assert record.plan_power_kw is not None and record.plan_power_kw < 0, where
        assert record.dispatch_mode == "dispatch", where
        assert record.dispatch_power_kw > 0, f"{where}: discharge must be positive"
    else:
        assert record.dispatch_mode != "dispatch", f"{where}: dispatch on a hold"
        assert record.dispatch_power_kw == 0.0, where
    by_register: dict[str, set] = {}
    for register, value in record.writes:
        if register in renewed:
            continue
        by_register.setdefault(register, set()).add(repr(value))
    clashes = {r: v for r, v in by_register.items() if len(v) > 1}
    assert not clashes, f"{where}: register written with different values {clashes}"


async def test_h3_plan_and_dispatch_stay_continuous_across_midnight(harness) -> None:
    await harness.advance_to(FIRST)
    records = await harness.run_rounds(ROUNDS)

    assert [r.local.strftime("%H:%M") for r in records] == [
        "23:00",
        "23:15",
        "23:30",
        "23:45",
        "00:00",
        "00:15",
        "00:30",
        "00:45",
    ]
    for record in records:
        _check_round(record)
    assert records[0].local.year == 2026 and records[-1].local.year == 2027
