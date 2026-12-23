"""The forecast split counts the EV once (measured EV plus the LP remainder)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor


def test_today_split_counts_the_ev_once(monkeypatch) -> None:
    day = SimpleNamespace(total_kwh=4.0, components_kwh={"ev": 1.0, "boiler": 0.5})
    load = SimpleNamespace(total_kwh=5.0, ev_kwh=3.0)
    monkeypatch.setattr(sensor, "_expectation_day", lambda c, o: day)
    monkeypatch.setattr(sensor, "household_load_today", lambda c: load)
    split = sensor._today_split(object())
    assert split["ev"] == pytest.approx(4.0)  # 3 measured + 1 planned, once
    assert "ev" not in split["components"]
    assert split["total"] == pytest.approx(9.0)
    assert split["base"] == pytest.approx(9.0 - 4.0 - 0.5)
    assert split["base"] + split["ev"] + sum(split["components"].values()) == (
        pytest.approx(split["total"])
    )


def test_today_split_house_5_ev_3_is_base_2_with_ev_in_the_role_map(
    monkeypatch,
) -> None:
    """House 5 kWh with EV 3 kWh and a stored ``ev`` role: base 2, EV once."""
    from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
    from custom_components.alpha_ems_manager.ems.forecast.device_roles import (
        resolve_device_roles,
    )
    from custom_components.alpha_ems_manager.ems_history import flex_roles

    roles = resolve_device_roles({CONF_DEVICE_ROLES: {"stat_a": "ev"}})
    assert roles["stat_a"] == "ev"
    assert flex_roles(roles) == frozenset()  # the EV is no flexible role

    day = SimpleNamespace(total_kwh=0.0, components_kwh={})
    load = SimpleNamespace(total_kwh=5.0, ev_kwh=3.0)
    monkeypatch.setattr(sensor, "_expectation_day", lambda c, o: day)
    monkeypatch.setattr(sensor, "household_load_today", lambda c: load)
    split = sensor._today_split(object())
    assert split["total"] == pytest.approx(5.0)
    assert split["ev"] == pytest.approx(3.0)
    assert split["base"] == pytest.approx(2.0)  # 5 - 3, not 5 - 3 - 3
