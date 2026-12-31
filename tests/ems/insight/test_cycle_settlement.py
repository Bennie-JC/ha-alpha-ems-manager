"""Cycle settlement: hand-computed add-up, PV-only, missing inputs, purity."""

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import cycle_settlement as cs
from custom_components.alpha_ems_manager.ems.insight.battery_inventory_buckets import (
    BucketState,
    add_grid,
    add_pv,
)
from custom_components.alpha_ems_manager.ems.insight.cycle_settlement import (
    settle_cycle,
)

RT = 81.0  # one-way efficiency 0.9


def _stock():
    s = add_grid(BucketState(), 6.0, 0.20)  # EUR 1.20
    return add_pv(s, 4.0, 0.05)  # 4 kWh at EUR 0 cost, missed export 0.20


def _settle(state=None, **kw):
    args = {
        "discharged_dc_kwh": 5.0,
        "discharge_price_eur_kwh": 0.40,
        "round_trip_efficiency_percent": RT,
        "standby_kw": 0.02,
        "hold_hours": 10.0,
        "wear_eur_per_dc_kwh": 0.02,
    }
    args.update(kw)
    return settle_cycle(state if state is not None else _stock(), **args)


def test_full_cycle_adds_up_exactly():
    r = _settle()
    # 5 kWh drawn at 60 % grid share: cost 0.6 * 1.20 * (5/10) ... = 0.60
    assert r.purchase_cost_eur == pytest.approx(0.60)
    assert r.gross_value_eur == pytest.approx(2.0)
    assert r.conversion_loss_eur == pytest.approx(0.2)  # 5 * 0.4 * 0.1
    assert r.standby_kwh == pytest.approx(0.2)
    assert r.standby_eur == pytest.approx(0.2 * 0.12)  # 0.12 EUR/kWh left
    assert r.wear_eur == pytest.approx(0.10)
    assert r.net_yield_eur == pytest.approx(2.0 - 0.60 - 0.2 - 0.024 - 0.10)
    assert r.net_yield_eur == pytest.approx(
        r.gross_value_eur
        - r.purchase_cost_eur
        - r.conversion_loss_eur
        - r.standby_eur
        - r.wear_eur
    )
    assert r.net_yield_reason is None


def test_pv_only_cycle_costs_zero_and_reports_missed_export():
    pv = add_pv(BucketState(), 10.0, 0.05)
    r = _settle(pv, discharged_dc_kwh=4.0)
    assert r.purchase_cost_eur == 0.0
    assert r.missed_export_eur == pytest.approx(0.20)
    assert r.standby_eur == 0.0
    assert r.net_yield_eur == pytest.approx(1.6 - 0.16 - 0.08)
    # missed export never enters the net yield
    assert r.net_yield_eur == pytest.approx(
        r.gross_value_eur - r.conversion_loss_eur - r.wear_eur
    )


@pytest.mark.parametrize(
    ("kw", "component", "reason"),
    [
        ({"discharged_dc_kwh": None}, "purchase_cost", cs.REASON_NO_DISCHARGE_KWH),
        ({"discharge_price_eur_kwh": None}, "conversion_loss", cs.REASON_NO_PRICE),
        (
            {"round_trip_efficiency_percent": None},
            "conversion_loss",
            cs.REASON_NO_EFFICIENCY,
        ),
        ({"standby_kw": None}, "standby", cs.REASON_NO_STANDBY),
        ({"hold_hours": None}, "standby", cs.REASON_NO_STANDBY),
        ({"wear_eur_per_dc_kwh": None}, "wear", cs.REASON_NO_WEAR),
    ],
)
def test_missing_input_gives_none_and_reason_never_zero(kw, component, reason):
    r = _settle(**kw)
    assert getattr(r, f"{component}_eur") is None
    assert getattr(r, f"{component}_reason") is not None
    assert r.net_yield_eur is None
    assert r.net_yield_reason == reason


def test_unknown_inventory_gives_none_purchase_and_net():
    lost = add_grid(BucketState(), 1.0, None)
    r = _settle(lost)
    assert r.purchase_cost_eur is None and r.purchase_cost_reason
    assert r.standby_eur is None
    assert r.net_yield_eur is None and r.net_yield_reason


def test_empty_inventory_is_not_a_zero_cost():
    r = _settle(BucketState())
    assert r.purchase_cost_eur is None
    assert r.net_yield_eur is None


def test_zero_hold_time_is_known_zero_standby():
    r = _settle(hold_hours=0.0)
    assert r.standby_kwh == 0.0
    assert r.standby_eur == 0.0
    assert r.standby_reason is None
    assert r.net_yield_eur is not None


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out.add(("." * node.level) + (node.module or ""))
    return out


def test_module_imports_no_coordinator_ha_store_or_writer():
    banned = ("homeassistant", "coordinator", "store", "writer", "ems_runner")
    for name in _imports(Path(cs.__file__)):
        assert not any(b in name for b in banned), name


def test_unknown_pv_export_price_keeps_purchase_cost_known():
    state = add_pv(add_grid(BucketState(), 6.0, 0.20), 4.0, None)
    r = _settle(state)
    assert r.purchase_cost_eur == pytest.approx(0.60)
    assert r.purchase_cost_reason is None
    assert r.missed_export_eur is None and r.missed_export_reason
    assert r.net_yield_eur is not None


def test_discharge_above_stock_is_unknown_not_understated():
    state = add_grid(BucketState(), 2.0, 0.20)
    r = _settle(state, discharged_dc_kwh=5.0)
    assert r.purchase_cost_eur is None
    assert r.purchase_cost_reason == cs.REASON_INVENTORY_SHORT
    assert r.net_yield_eur is None
    assert r.net_yield_reason is not None


def test_discharge_equal_to_stock_is_not_short():
    r = _settle(add_grid(BucketState(), 5.0, 0.20), standby_kw=0.0)
    assert r.purchase_cost_eur == pytest.approx(1.0)
    assert r.net_yield_eur is not None


# --- unnecessary-cycle flag (all inputs synthetic) ---------------------------
from datetime import UTC, datetime, timedelta  # noqa: E402

_T0 = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)


def _path(values):
    """Synthetic price path: one quarter per value from midnight UTC."""
    return [
        ((_T0 + timedelta(minutes=15 * i)).isoformat(), v) for i, v in enumerate(values)
    ]


def _cyc(charged=2.0, discharged=2.0, start=_T0):
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(hours=3)).isoformat(),
        "charged_kwh": charged,
        "discharged_kwh": discharged,
    }


def test_profitable_later_sale_is_not_flagged() -> None:
    prices = _path([0.10] * 4 + [0.40] * 4)  # sold at 0.40 > 0.10 + margin + wear
    res, why = cs.flag_unnecessary_cycles([_cyc()], prices, 0.02)
    assert why is None and res.count == 0 and res.kwh == 0 and res.eur == 0


def test_no_profitable_discharge_is_flagged_with_kwh_and_eur() -> None:
    prices = _path([0.10] * 8)  # flat: nothing above 0.10 + margin + wear
    res, why = cs.flag_unnecessary_cycles([_cyc(charged=2.0)], prices, 0.02)
    assert why is None and res.count == 1 and res.kwh == 2.0
    assert res.eur == pytest.approx(2.0 * 0.02)
    assert res.reasons == (cs.UNNECESSARY_NO_PROFIT,)


def test_price_beyond_the_window_does_not_save_the_cycle() -> None:
    late = [0.10] * int(cs.UNNECESSARY_WINDOW_HOURS * 4 + 4) + [0.90]
    res, _ = cs.flag_unnecessary_cycles([_cyc()], _path(late), 0.02)
    assert res.count == 1


def test_profitable_but_mostly_unsold_flags_the_remainder() -> None:
    prices = _path([0.10] * 4 + [0.40] * 4)
    res, _ = cs.flag_unnecessary_cycles([_cyc(4.0, 1.0)], prices, 0.02)
    assert res.count == 1 and res.kwh == 3.0 and res.eur == 0
    assert res.reasons == (cs.UNNECESSARY_INVENTORY,)


def test_missing_inputs_are_never_flagged() -> None:
    assert cs.flag_unnecessary_cycles([], _path([0.1]), 0.02) == (
        None,
        cs.UNNECESSARY_NO_CYCLES,
    )
    assert cs.flag_unnecessary_cycles([_cyc()], _path([0.1]), None)[0] is None
    res, _ = cs.flag_unnecessary_cycles([_cyc(charged=None)], _path([0.1] * 8), 0.02)
    assert res.count == 0 and res.skipped == 1
    res, _ = cs.flag_unnecessary_cycles([_cyc()], [], 0.02)
    assert res.count == 0 and res.skipped == 1
