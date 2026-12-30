"""Option ``learned_base_subtract_airco`` (#5136): night fixture, off vs on.

The planner reads the learned base through the forecast. On a synthetic night
(22:00-06:00, airco running 0.10 kWh per quarter, house 0.40 kWh per quarter) the
forecast intervals that feed the plan load are compared for the option absent,
at its default (off) and on.

* absent == default off, interval for interval (so the battery rows and the
  reserve, which only read this series, cannot move);
* on: every night quarter drops by exactly the airco energy removed (0.10 kWh),
  quarters without airco energy are unchanged. That is the only change: a lower
  base load.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_ROLES,
    CONF_LEARNED_BASE_SUBTRACT_AIRCO,
    DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO,
)
from custom_components.alpha_ems_manager.ems.forecast.device_roles import (
    learned_base_subtract_roles,
)
from custom_components.alpha_ems_manager.forecast import (
    build_forecast,
    collect_forecast_inputs,
)

from .synthetic import TZ, empty_day

TODAY = date(2026, 8, 19)
AIRCO_KWH = 0.10
HOUSE_KWH = 0.40
ROLES = {CONF_DEVICE_ROLES: {"sensor.airco_energy": "airco"}}


def _is_night(index: int) -> bool:
    return index < 24 or index >= 88


def _history():
    records = []
    for offset in range(1, 8):
        record = empty_day(TODAY - timedelta(days=offset), TZ)
        for index in range(record.interval_count):
            record.record_interval(
                index,
                measured_kwh=HOUSE_KWH,
                ev_kwh=0.0,
                ev_expected=True,
                role_kwh={"airco": AIRCO_KWH if _is_night(index) else 0.0},
            )
        records.append(record)
    return records


def _forecast(options):
    records = _history()
    roles = learned_base_subtract_roles(options)
    inputs = collect_forecast_inputs(records, TODAY, roles)
    return build_forecast(records, TODAY, TODAY + timedelta(days=1), TZ, inputs)


def test_absent_equals_default_off_and_on_differs_by_the_airco_energy() -> None:
    absent = _forecast(dict(ROLES))
    default = _forecast(
        {**ROLES, CONF_LEARNED_BASE_SUBTRACT_AIRCO: DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO}
    )
    on = _forecast({**ROLES, CONF_LEARNED_BASE_SUBTRACT_AIRCO: True})

    assert absent.available and on.available
    assert absent.intervals == default.intervals
    assert absent.filled == default.filled
    assert absent.intervals[0] == pytest.approx(HOUSE_KWH)

    for index, (before, after) in enumerate(
        zip(absent.intervals, on.intervals, strict=True)
    ):
        removed = AIRCO_KWH if _is_night(index) else 0.0
        assert before - after == pytest.approx(removed), index


# -- through the real coordinator refresh (plan level) ----------------------

from custom_components.alpha_ems_manager.ems_bridge import entry_options  # noqa: E402
from tests.forecast_helpers import local, refresh_at, seed  # noqa: E402
from tests.frank_capture import synthetic_day  # noqa: E402
from tests.test_beta24_live_charge import charge_now_price  # noqa: E402

NIGHT = date(2026, 8, 19)


def _night_history() -> dict:
    records = {}
    # Offset 0 is today, measured up to 22:00 (88 quarters elapsed at 22:05).
    for offset in range(0, 7):
        record = empty_day(NIGHT - timedelta(days=offset), TZ)
        count = 88 if offset == 0 else record.interval_count
        for index in range(count):
            record.record_interval(
                index,
                measured_kwh=HOUSE_KWH,
                ev_kwh=None,
                ev_expected=False,
                role_kwh={"airco": AIRCO_KWH if _is_night(index) else 0.0},
            )
        records[record.day] = record
    return records


async def _plan_run(hass, entry, frank, extra: dict) -> dict:
    """Set the options, refresh the real coordinator at 22:05, return the plan."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **ROLES, **extra}
    )
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    seed(coordinator, _night_history())
    frank.publish(today=synthetic_day(NIGHT, price_at=charge_now_price), tomorrow=None)
    await refresh_at(coordinator, local(NIGHT, 22, 5))
    plan = coordinator.data["battery_plan"]
    assert plan is not None and plan.reference is not None
    snapshot_defs = {
        s.baseline_definition for s in coordinator.history.snapshots(NIGHT)
    }
    return {
        "subtract": learned_base_subtract_roles(entry_options(coordinator)),
        "decision": (
            plan.decision.action,
            plan.decision.request.power_kw,
            plan.decision.allowed_energy_ac_kwh,
        ),
        "reserve": plan.reserve,
        "state": plan.state,
        "load": [d.baseline_kwh for d in plan.reference.demands],
        "today": list(coordinator.data["today_baseline"].intervals),
        "so_far": coordinator.data["today"].actual_so_far_kwh,
        "ratio": coordinator.data["today"].adaptation_ratio,
        "definitions": snapshot_defs,
    }


@pytest.mark.usefixtures("setup_integration")
async def test_coordinator_plan_off_is_identical_and_on_only_lowers_the_load(
    hass, setup_integration, frank
) -> None:
    """Real refresh at 22:05 with airco on the night quarters (0.10 kWh each).

    Option absent and option False give the same plan: decision, reserve, battery
    state, the load series the plan walks and the issued ``baseline_definition``.
    With the option on, the only change in the plan inputs is the load: every
    walked quarter that carries airco energy is exactly 0.10 kWh lower, the others
    are unchanged; reserve and battery state do not move, and a new
    snapshot is issued with ``+airco``.
    """
    entry = setup_integration
    absent = await _plan_run(hass, entry, frank, {})
    off = await _plan_run(hass, entry, frank, {CONF_LEARNED_BASE_SUBTRACT_AIRCO: False})
    on = await _plan_run(hass, entry, frank, {CONF_LEARNED_BASE_SUBTRACT_AIRCO: True})

    assert absent["subtract"] == () and off["subtract"] == ()
    assert on["subtract"] == ("airco",)
    assert absent == off
    assert absent["definitions"] == {"none"}

    # measured_baseline / baseline_so_far share the forecast's definition: the
    # actual so far drops by the airco energy of the 24 elapsed night quarters
    # and the adaptation ratio stays neutral in every state.
    assert absent["so_far"] == pytest.approx(HOUSE_KWH * 88)
    assert on["so_far"] == pytest.approx(HOUSE_KWH * 88 - AIRCO_KWH * 24)
    assert absent["ratio"] == off["ratio"] == on["ratio"] == pytest.approx(1.0)

    assert on["reserve"] == absent["reserve"]
    assert on["state"] == absent["state"]
    # Snapshots accumulate per target day: the old ones stay, the new one is tagged.
    assert on["definitions"] == {"none", "none+airco"}

    walked = [
        (before, after)
        for before, after in zip(absent["load"], on["load"], strict=True)
    ]
    assert any(before is not None for before, _ in walked)
    first = 96 - len(walked)  # the plan walks the rest of today
    for offset, (before, after) in enumerate(walked):
        if before is None:
            assert after is None
            continue
        removed = AIRCO_KWH if _is_night(first + offset) else 0.0
        assert before - after == pytest.approx(removed), first + offset

    for index, (before, after) in enumerate(
        zip(absent["today"], on["today"], strict=True)
    ):
        removed = AIRCO_KWH if _is_night(index) else 0.0
        assert before - after == pytest.approx(removed), index
