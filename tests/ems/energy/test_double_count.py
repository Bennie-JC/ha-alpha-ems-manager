"""Scenario tests for base-load double counts (synthetic data only).

Each test records one suspected double count: the trained base load plus a
modelled asset must equal the measured household load. Where a sub-meter
exists the derivation guarantees it; where none exists the energy cannot be
separated, so the quarter must be skipped when the load is known to be
configured, and the limit is pinned where it is not.
"""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
from custom_components.alpha_ems_manager.ems.energy.load_flow import (
    quarter_base_kwh,
    separate,
)
from custom_components.alpha_ems_manager.ems.forecast.device_roles import (
    resolve_device_roles,
)
from custom_components.alpha_ems_manager.ems_history import (
    FLEX_ROLES,
    add_back_flexible,
    base_quarter_kwh,
    flex_roles,
    history_from_days,
)
from custom_components.alpha_ems_manager.storage import DayRecord

TZ = "Europe/Amsterdam"
MEASURED = 1.5
EV_KWH = 1.0


def _day(*, ev, ev_expected, roles=None) -> DayRecord:
    record = DayRecord(day=date(2027, 1, 1), tz_key=TZ, interval_count=96)
    for i in range(96):
        record.record_interval(
            i,
            measured_kwh=MEASURED,
            ev_kwh=ev,
            ev_expected=ev_expected,
            role_kwh=roles,
        )
    return record


def _values(record: DayRecord, flex=()) -> list[float]:
    history = history_from_days([record], date(2027, 1, 2), record.tz, flex)
    return [v for _, v in history]


def test_ev_session_with_meter_base_plus_ev_equals_measured() -> None:
    values = _values(_day(ev=EV_KWH, ev_expected=True))
    assert len(values) == 96
    assert all(v + EV_KWH == pytest.approx(MEASURED) for v in values)


def test_ev_expected_without_reading_is_skipped_not_double_counted() -> None:
    """A configured EV whose meter has no sample must not stay in the base."""
    assert _values(_day(ev=None, ev_expected=True)) == []


def test_ev_session_without_any_ev_meter_cannot_be_separated() -> None:
    """No EV meter configured: the session stays in base (known limit).

    The derivation has no signal to remove it, so base + a planned EvCharger
    exceeds the measured load by exactly the session energy. Pinned so a fix
    in the data source (an EV signal) shows up here.
    """
    values = _values(_day(ev=None, ev_expected=False))
    assert values and all(v == pytest.approx(MEASURED) for v in values)
    assert values[0] + EV_KWH == pytest.approx(MEASURED + EV_KWH)


@pytest.mark.parametrize("role", ["boiler", "airco"])
def test_metered_modelled_role_base_plus_role_equals_measured(role: str) -> None:
    roles = {role: 0.4}
    record = _day(ev=None, ev_expected=False, roles=roles)
    values = _values(record, {role})
    assert values and all(v + 0.4 == pytest.approx(MEASURED) for v in values)
    flow = separate([MEASURED], {role: [0.4]})
    assert flow.base[0] + 0.4 + flow.residual[0] == pytest.approx(MEASURED)


@pytest.mark.parametrize("role", ["boiler", "airco"])
def test_unmetered_modelled_role_stays_in_base(role: str) -> None:
    """A role modelled as an asset but without a sub-meter role (known limit).

    ``flex_roles`` is empty, so nothing is subtracted; the LP asset then adds
    the role on top of a base that still contains it. Pinned as a guard.
    """
    assert flex_roles({}) == frozenset()
    assert base_quarter_kwh(MEASURED, None, False, {}, flex_roles({})) == MEASURED
    # a classified role that is modelled is never added back on top
    assert add_back_flexible([0.5, 0.5], {role: [0.4, 0.4]}, frozenset({role})) == [
        0.5,
        0.5,
    ]


def test_both_entry_points_share_one_derivation() -> None:
    record = _day(ev=EV_KWH, ev_expected=True)
    for ev, expected in ((EV_KWH, True), (None, True), (None, False)):
        assert base_quarter_kwh(MEASURED, ev, expected, None, ()) == quarter_base_kwh(
            MEASURED, ev, expected, None, ()
        )
    assert record.baseline_at(0) == quarter_base_kwh(MEASURED, EV_KWH, True, None, ())


def test_flex_roles_constant_never_contains_ev() -> None:
    assert "ev" not in FLEX_ROLES


def test_flex_roles_drops_a_stored_ev_role() -> None:
    assert flex_roles({"stat_a": "ev", "stat_b": "boiler"}) == frozenset({"boiler"})


def test_ev_in_the_role_map_still_subtracts_the_ev_once() -> None:
    options = {CONF_DEVICE_ROLES: {"stat_a": "ev", "stat_b": "boiler"}}
    roles = resolve_device_roles(options)
    assert roles["stat_a"] == "ev"
    flex = flex_roles(roles)
    assert flex == frozenset({"boiler"})
    # House 5 kWh, EV 3 kWh, the boiler has no sample in this quarter set.
    assert base_quarter_kwh(5.0, 3.0, True, {"boiler": 0.0}, flex) == pytest.approx(2.0)
    # The ``ev`` sub-meter sample must not be taken out a second time.
    assert base_quarter_kwh(
        5.0, 3.0, True, {"boiler": 0.0, "ev": 3.0}, flex
    ) == pytest.approx(2.0)
