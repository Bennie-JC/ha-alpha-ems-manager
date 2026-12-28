"""Grid / own-PV bucket inventory: synthetic prices only."""

from __future__ import annotations

import ast
import pathlib

import pytest

from custom_components.alpha_ems_manager.ems.insight import (
    battery_inventory_buckets as b,
)

PKG = pathlib.Path(b.__file__).parents[2]
MODULE = pathlib.Path(b.__file__)


def _state():
    s = b.add_grid(b.BucketState(), 4.0, 0.30)
    return b.add_pv(s, 6.0, 0.10)


def test_grid_enters_at_import_price_pv_at_zero():  # AC-1
    s = _state()
    assert s.grid.kwh_dc == pytest.approx(4.0)
    assert s.grid.value_eur == pytest.approx(1.2)
    assert s.pv_kwh_dc == pytest.approx(6.0)
    assert b.grid_average_price_eur_kwh(s).value == pytest.approx(0.30)
    assert b.blended_average_price_eur_kwh(s).value == pytest.approx(0.12)


def test_missed_export_separate_and_does_not_touch_grid_average():  # AC-2
    base = b.add_grid(b.BucketState(), 4.0, 0.30)
    avg_before = b.grid_average_price_eur_kwh(base).value
    s = b.add_pv(base, 6.0, 0.10)
    assert b.missed_export_value_eur(s).value == pytest.approx(0.6)
    assert b.grid_average_price_eur_kwh(s).value == avg_before
    assert s.grid == base.grid
    # negative export price is floored at zero
    neg = b.add_pv(base, 2.0, -0.05)
    assert b.missed_export_value_eur(neg).value == 0.0


@pytest.mark.parametrize("take", [1.0, 5.0, 9.99])
def test_draw_pro_rata_conserves_kwh_and_cost(take):  # AC-3
    s = _state()
    r = b.draw(s, take)
    assert r.grid_kwh == pytest.approx(take * 0.4)
    assert r.pv_kwh == pytest.approx(take * 0.6)
    assert r.grid_kwh + r.pv_kwh == pytest.approx(take)
    assert r.cost_eur == pytest.approx(r.grid_kwh * 0.30)
    assert r.state.total_kwh_dc == pytest.approx(10.0 - take)
    assert r.state.grid.value_eur + r.cost_eur == pytest.approx(1.2)
    assert r.missed_export_eur + r.state.missed_export_eur == pytest.approx(0.6)
    assert b.grid_average_price_eur_kwh(r.state).value == pytest.approx(0.30)


def test_standby_loss_draws_pro_rata():  # AC-3
    r = b.standby_loss(_state(), 0.5)
    assert r.grid_kwh == pytest.approx(0.2)
    assert r.pv_kwh == pytest.approx(0.3)
    assert r.cost_eur == pytest.approx(0.06)


def test_overdraw_empties_and_records_shortfall():  # AC-3
    r = b.draw(_state(), 12.0)
    assert r.state.total_kwh_dc == 0.0
    assert r.state.shortfall_kwh == pytest.approx(2.0)
    assert r.grid_kwh + r.pv_kwh == pytest.approx(10.0)
    assert r.cost_eur == pytest.approx(1.2)


def test_many_small_draws_conserve():  # AC-3 rounding drift
    s = _state()
    cost = grid = pv = 0.0
    for _ in range(1000):
        r = b.draw(s, 0.01)
        s = r.state
        cost += r.cost_eur
        grid += r.grid_kwh
        pv += r.pv_kwh
    assert grid + pv == pytest.approx(10.0)
    assert cost == pytest.approx(1.2)
    assert s.total_kwh_dc == pytest.approx(0.0, abs=1e-6)


def test_missing_import_price_is_none_with_reason_not_zero():  # AC-4
    s = b.add_grid(_state(), 1.0, None)
    assert s.is_unknown
    assert b.grid_average_price_eur_kwh(s) == b.CostPerKwh(None, b.REASON_UNKNOWN_PRICE)
    r = b.draw(s, 1.0)
    assert r.cost_eur is None and r.reason == b.REASON_UNKNOWN_PRICE
    # sticky
    assert b.add_grid(s, 1.0, 0.2).is_unknown


def test_missing_export_price_only_unknown_missed_value():  # AC-4
    s = b.add_pv(b.add_grid(b.BucketState(), 4.0, 0.30), 6.0, None)
    assert not s.is_unknown
    assert b.missed_export_value_eur(s) == b.CostPerKwh(None, b.REASON_UNKNOWN_PRICE)
    assert b.grid_average_price_eur_kwh(s).value == pytest.approx(0.30)
    r = b.draw(s, 1.0)
    assert r.missed_export_eur is None
    assert r.cost_eur == pytest.approx(0.12)


@pytest.mark.parametrize("bad", [None, float("nan"), -1.0])
def test_unknown_soc_step_or_flow_is_none(bad):  # AC-4
    r = b.standby_loss(_state(), bad)
    assert r.cost_eur is None and r.grid_kwh is None and r.pv_kwh is None
    assert r.reason is not None
    assert b.grid_average_price_eur_kwh(r.state).value is None
    assert b.draw(_state(), bad).cost_eur is None


def test_empty_average_is_none_with_reason():  # AC-4
    assert b.grid_average_price_eur_kwh(b.BucketState()) == b.CostPerKwh(
        None, b.REASON_EMPTY
    )


def _imports(path: pathlib.Path) -> list[str]:
    out: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            out.append("." * node.level + (node.module or ""))
            out += [a.name for a in node.names]
    return out


def test_module_imports_nothing_forbidden():  # AC-5
    forbidden = ("coordinator", "backup_reserve", "homeassistant", "store")
    for name in _imports(MODULE):
        assert not any(f in name for f in forbidden), name


# The pure per-cycle settlement (#3791) and the display-only store that
# persists the bucket state (#3790) are the allowed readers; diagnostics reads
# only the two valuation ids for the ``valuation_basis`` block. The pure,
# record-only flow allocation (#4814) reads ``draw`` on a passed-in pre-quarter
# state for the discharge split and never touches a store.
ALLOWED_READERS = frozenset(
    {
        "battery_flow_allocation.py",
        "cycle_settlement.py",
        "cycle_detection.py",
        "ems_purchase_value_store.py",
        "diagnostics.py",
    }
)


def test_no_other_module_imports_the_new_module():  # AC-6
    for path in PKG.rglob("*.py"):
        if path == MODULE or path.name in ALLOWED_READERS:
            continue
        assert "battery_inventory_buckets" not in "".join(_imports(path)), path


# Modules that build the realised sum and the day-row totals (stored-value
# valuation). None of them may read the purchase-value inventory.
REALISED_MODULES = (
    "ems/insight/day_history.py",
    "ems/insight/accounting.py",
    "net_return.py",
    "ems/insight/return_levels.py",
    "ems_finance_day_store.py",
)
INVENTORY_NAMES = (
    "battery_inventory_buckets",
    "charge_cost_inventory",
    "cycle_settlement",
    "BucketState",
)


def _reads_inventory(source: str) -> list[str]:
    hits: list[str] = []
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [a.name for a in node.names]
        elif isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
        hits += [n for n in names if any(i in n for i in INVENTORY_NAMES)]
    return hits


def test_guard_detects_an_inventory_value_in_a_realised_sum():  # AC-2 counter-proof
    bad = (
        "from .battery_inventory_buckets import BucketState\n"
        "def net(s, gross):\n    return gross + s.grid.value_eur\n"
    )
    assert _reads_inventory(bad)
    assert not _reads_inventory("def net(g, w, sv):\n    return g - w + sv\n")


def test_realised_sums_and_day_rows_never_read_the_inventory():  # AC-2
    for rel in REALISED_MODULES:
        path = PKG / rel
        assert path.exists(), rel
        assert _reads_inventory(path.read_text()) == [], rel


def test_valuation_ids_are_distinct():  # AC-1
    assert b.VALUATION_INVENTORY_AVERAGE_COST == "inventory_average_cost"
    assert b.VALUATION_STORED_VALUE_RATE == "stored_value_rate"
