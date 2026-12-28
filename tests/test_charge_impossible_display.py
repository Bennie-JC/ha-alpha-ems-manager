"""next_action / economic_action never show charge when charging is impossible.

Display only (#4782). Stubs the coordinator the way the other sensor tests do.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.normalization import PowerFlows


def _coord(
    monkeypatch,
    *,
    soc,
    pv_w=None,
    load_w=None,
    battery_kwh=0.0,
    action="charge",
    view=None,
    verdict=None,
    floor_held=False,
):
    row = SimpleNamespace(action=action, battery_kwh=battery_kwh)
    c = SimpleNamespace(
        read_soc_percent=lambda: soc,
        read_flows=lambda: PowerFlows(house_load_w=load_w, pv_w=pv_w),
        lp_plan_view=lambda: object(),
        battery_held_at_floor=lambda: floor_held,
    )
    monkeypatch.setattr(s, "_lp_current_row", lambda *_: row)
    monkeypatch.setattr(s, "_lp_not_steering", lambda _c: False)
    monkeypatch.setattr(s, "_modelled_display_action", lambda _c: None)
    monkeypatch.setattr(s, "_refused_charge_decision", lambda _c: None)
    monkeypatch.setattr(s, "_reserve_held", lambda _c: verdict)
    monkeypatch.setattr(s, "_executing_view", lambda _c: view or {})
    return c


def _both(c):
    return s._ng_next_action_value(c), s._economic_action_value(c)


@pytest.mark.parametrize(
    ("soc", "charge"),
    [(50, True), (98.9, True), (99.0, False), (99.2, False), (100, False)],
)
def test_soc_ceiling(monkeypatch, soc, charge) -> None:
    c = _coord(monkeypatch, soc=soc, battery_kwh=1.0)
    nxt, eco = _both(c)
    if charge:
        assert (nxt, eco) == ("charge", "charge")
    else:
        assert nxt == "self_consume"
        assert eco == "idle"


def test_ac1_soc_992_power_zero(monkeypatch) -> None:
    c = _coord(monkeypatch, soc=99.2, battery_kwh=0.0)
    assert "charge" not in _both(c)


def test_ac2_planned_charge_kept(monkeypatch) -> None:
    c = _coord(monkeypatch, soc=60, pv_w=220, load_w=1090, battery_kwh=0.5)
    assert _both(c) == ("charge", "charge")


@pytest.mark.parametrize(
    ("pv_w", "load_w", "power", "charge"),
    [
        (220, 1090, 0.0, False),  # PV below load, nothing planned
        (1500, 1090, 0.0, True),  # PV covers the load
        (220, 1090, 0.5, True),  # a real planned power stays
        (None, 1090, 0.0, True),  # unknown PV: today's value
        (220, None, 0.0, True),  # unknown load: today's value
    ],
)
def test_pv_below_load(monkeypatch, pv_w, load_w, power, charge) -> None:
    c = _coord(monkeypatch, soc=60, pv_w=pv_w, load_w=load_w, battery_kwh=power)
    nxt, eco = _both(c)
    assert (nxt == "charge") is charge
    assert (eco == "charge") is charge


def test_unknown_soc_keeps_today(monkeypatch) -> None:
    c = _coord(monkeypatch, soc=None, battery_kwh=1.0)
    assert _both(c) == ("charge", "charge")


def test_reserve_hold_shows_hold_on_economic(monkeypatch) -> None:
    c = _coord(monkeypatch, soc=99.2, verdict=True)
    assert s._economic_action_value(c) == "hold"


@pytest.mark.parametrize("soc", [50, 99.2, 100])
def test_ac3_owned_running_charge_command_stays_charge(monkeypatch, soc) -> None:
    view = {"owned": True, "power_kw": 2.0, "intent": "grid_charge"}
    c = _coord(monkeypatch, soc=soc, battery_kwh=0.0, view=view)
    monkeypatch.setattr(s, "_executing_action", lambda _v: "charge")
    assert s._economic_action_value(c) == "charge"


@pytest.mark.parametrize("verdict", [True, False, None])
@pytest.mark.parametrize("floor_held", [True, False])
@pytest.mark.parametrize("row_action", ["charge", "export", "hold"])
def test_ac4_held_at_reserve_same_on_both(
    monkeypatch, verdict, floor_held, row_action
) -> None:
    c = _coord(
        monkeypatch,
        soc=60,
        action=row_action,
        verdict=verdict,
        floor_held=floor_held,
    )
    monkeypatch.setattr(s, "_lp_current_index", lambda _v: 0)
    monkeypatch.setattr(s, "_recovery_marker", lambda _c: None)
    monkeypatch.setattr(s, "_readback_age_s", lambda _c: None)
    monkeypatch.setattr(s, "_self_consume_power_kw", lambda _c: None)
    monkeypatch.setattr(s, "_lp_row_attributes", lambda _c: {})
    monkeypatch.setattr(s, "_plan_meta", lambda _c: {})
    monkeypatch.setattr(s, "_display_only_meta", lambda _c: {})
    monkeypatch.setattr(s, "_lp_next_action", lambda *_a, **_k: ("idle", {}))
    c.display_plan_view = lambda: object()
    expected = verdict if verdict is not None else floor_held
    a = s._ng_next_action_attributes(c)["held_at_reserve"]
    b = s._next_planned_action_attributes(c)["held_at_reserve"]
    assert a == b == expected
