"""Tests for the average-cost battery inventory."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import charge_cost_inventory as cci
from custom_components.alpha_ems_manager.ems.insight.charge_cost_inventory import (
    InventoryState,
    apply_quarter,
    average_price_eur_kwh,
    cost_per_available_kwh,
    total_value_eur,
)

ALLOWED_READERS: frozenset[str] = frozenset(
    {
        "ems/insight/battery_inventory_buckets",
        "ems_purchase_value_store",
    }
)
FORBIDDEN_PREFIXES = (
    "homeassistant",
    "custom_components.alpha_ems_manager.ems_runner",
    "custom_components.alpha_ems_manager.coordinator",
    "custom_components.alpha_ems_manager.backup_reserve",
)
PKG = Path(cci.__file__).parents[2]  # .../alpha_ems_manager
MOD = "charge_cost_inventory"


def q(state, ch=0.0, dis=0.0, imp=0.2, exp=0.05, share=1.0):
    return apply_quarter(state, ch, dis, imp, exp, share)


def test_charge_adds_kwh_and_value():
    s = q(InventoryState(), ch=2.0, imp=0.25)
    assert s.kwh_dc == 2.0 and s.value_eur == pytest.approx(0.5)


def test_discharge_keeps_average_price():
    s = q(q(InventoryState(), ch=2.0, imp=0.10), ch=2.0, imp=0.30)
    assert average_price_eur_kwh(s).value == pytest.approx(0.20)
    s = q(s, dis=1.0)
    assert s.kwh_dc == pytest.approx(3.0)
    assert average_price_eur_kwh(s).value == pytest.approx(0.20)


def test_total_value_is_kwh_times_average():
    s = q(q(InventoryState(), ch=2.0, imp=0.10), ch=2.0, imp=0.30, dis=1.0)
    assert total_value_eur(s) == pytest.approx(s.kwh_dc * 0.20)


def test_pv_charge_valued_at_floored_export_price():
    s = q(InventoryState(), ch=1.0, exp=0.08, share=0.0)
    assert s.value_eur == pytest.approx(0.08)
    s = q(InventoryState(), ch=1.0, exp=-0.05, share=0.0)
    assert s.value_eur == 0.0 and s.kwh_dc == 1.0


def test_grid_share_blend():
    s = q(InventoryState(), ch=1.0, imp=0.30, exp=0.10, share=0.5)
    assert s.value_eur == pytest.approx(0.20)


def test_cost_per_available_kwh_includes_loss_and_wear():
    s = q(InventoryState(), ch=1.0, imp=0.20)
    r = cost_per_available_kwh(s, 81.0, 0.02)  # one-way 0.9
    assert r.value == pytest.approx(0.20 / 0.9 + 0.02) and r.reason is None


@pytest.mark.parametrize("eff", [None, math.nan, 0.0, -5.0, math.inf])
def test_unknown_efficiency_is_none_with_reason(eff):
    s = q(InventoryState(), ch=1.0)
    r = cost_per_available_kwh(s, eff, 0.0)
    assert r.value is None and r.reason == cci.REASON_UNKNOWN_EFFICIENCY


def test_unknown_wear_and_empty_stock():
    s = q(InventoryState(), ch=1.0)
    assert cost_per_available_kwh(s, 90.0, None).reason == cci.REASON_UNKNOWN_WEAR
    r = cost_per_available_kwh(InventoryState(), 90.0, 0.0)
    assert r.value is None and r.reason == cci.REASON_EMPTY


@pytest.mark.parametrize(
    ("ch", "dis", "imp", "exp", "reason"),
    [
        (1.0, 0.0, None, 0.1, cci.REASON_UNKNOWN_PRICE),
        (1.0, 0.0, math.nan, 0.1, cci.REASON_UNKNOWN_PRICE),
        (1.0, 0.0, math.inf, 0.1, cci.REASON_UNKNOWN_PRICE),
        (math.nan, 0.0, 0.2, 0.1, cci.REASON_UNKNOWN_FLOW),
        (math.inf, 0.0, 0.2, 0.1, cci.REASON_UNKNOWN_FLOW),
        (None, 0.0, 0.2, 0.1, cci.REASON_UNKNOWN_FLOW),
        (-1.0, 0.0, 0.2, 0.1, cci.REASON_UNKNOWN_FLOW),
        (0.0, -1.0, 0.2, 0.1, cci.REASON_UNKNOWN_FLOW),
        (0.0, math.nan, 0.2, 0.1, cci.REASON_UNKNOWN_FLOW),
    ],
)
def test_bad_input_gives_unknown_state_never_zero(ch, dis, imp, exp, reason):
    base = q(InventoryState(), ch=5.0)
    s = apply_quarter(base, ch, dis, imp, exp, 1.0)
    assert s.unknown_reason == reason
    assert total_value_eur(s) is None
    avg = average_price_eur_kwh(s)
    assert avg.value is None and avg.reason == reason
    assert cost_per_available_kwh(s, 90.0, 0.0).value is None


def test_unknown_is_sticky():
    s = apply_quarter(InventoryState(), math.nan, 0.0, 0.2, 0.1, 1.0)
    s2 = q(s, ch=1.0)
    assert s2.unknown_reason == cci.REASON_UNKNOWN_FLOW and s2 is s


def test_unneeded_price_may_be_unknown():
    s = apply_quarter(InventoryState(), 1.0, 0.0, None, 0.1, 0.0)
    assert not s.is_unknown
    s = apply_quarter(InventoryState(), 0.0, 0.0, None, None, 1.0)
    assert not s.is_unknown


@pytest.mark.parametrize("share", [None, math.nan, -0.1, 1.5])
def test_bad_grid_share(share):
    s = apply_quarter(InventoryState(), 1.0, 0.0, 0.2, 0.1, share)
    assert s.unknown_reason == cci.REASON_UNKNOWN_GRID_SHARE


def test_over_discharge_empties_and_flags_shortfall():
    s = q(InventoryState(), ch=2.0, imp=0.2)
    s = q(s, dis=3.5)
    assert s.kwh_dc == 0.0 and s.value_eur == 0.0
    assert s.shortfall_kwh == pytest.approx(1.5)
    assert not s.is_unknown


def test_exact_discharge_empties_without_shortfall():
    s = q(q(InventoryState(), ch=2.0), dis=2.0)
    assert s.kwh_dc == 0.0 and s.shortfall_kwh == 0.0


def test_charge_booked_before_discharge_in_same_quarter():
    s = q(InventoryState(), ch=1.0, dis=1.0)
    assert s.shortfall_kwh == 0.0


def test_state_is_immutable_and_input_untouched():
    s0 = InventoryState()
    q(s0, ch=1.0)
    assert s0 == InventoryState()
    with pytest.raises(AttributeError):
        s0.kwh_dc = 1.0  # type: ignore[misc]


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out.add(("." * node.level) + (node.module or ""))
            out |= {
                ("." * node.level) + (node.module or "") + "." + a.name
                for a in node.names
            }
    return out


def test_module_imports_no_ha_or_steering():
    mods = _imports(Path(cci.__file__))
    for m in mods:
        assert not m.startswith(FORBIDDEN_PREFIXES), m
        assert not m.startswith(".."), m  # nothing above the insight package
        assert not any(
            w in m for w in ("ems_runner", "coordinator", "backup_reserve", "write")
        ), m


def test_readers_equal_allow_list():
    readers: set[str] = set()
    for path in PKG.rglob("*.py"):
        if path.name == f"{MOD}.py":
            continue
        if any(
            m == MOD or m.endswith("." + MOD) or m.endswith(f".{MOD}")
            for m in _imports(path)
        ):
            readers.add(path.relative_to(PKG).with_suffix("").as_posix())
    assert readers == set(ALLOWED_READERS)
