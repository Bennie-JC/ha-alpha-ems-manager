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
