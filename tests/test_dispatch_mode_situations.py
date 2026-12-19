"""Per-situation dispatch modes and the synthetic PV-aware mode model."""

from custom_components.alpha_ems_manager import dispatch as d
from custom_components.alpha_ems_manager.const import (
    CONTROL_EXECUTABLE_DISPATCH_MODES,
)

# ASSUMPTION (unconfirmed on the device): the community dispatch page
# https://projects.hillviewlodge.ie/alphaess/#dispatch, which is NOT official
# AlphaESS documentation, says mode 2 at power 0 pins battery power at 0 (PV
# surplus is exported) and mode 1 charges from PV only with discharge blocked.


def test_hold_store_pv_is_never_mode_1_and_not_executable():
    m = d.mode_for_situation(d.SITUATION_HOLD_STORE_PV, floor_percent=35)
    assert m.mode == 2 and m.mode != 1
    assert (m.power_kw, m.cutoff_percent) == (0.0, 35)
    assert m.reason == "hold_store_pv_disabled_eps_unproven"
    assert m.executable is False
    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES


def test_no_hold_situation_yields_mode_1():
    assert not hasattr(d, "SITUATION_RESERVE")
    hold = d.mode_for_situation(d.SITUATION_HOLD, floor_percent=40)
    store = d.mode_for_situation(d.SITUATION_HOLD_STORE_PV, floor_percent=40)
    assert (hold.mode, hold.power_kw, hold.cutoff_percent) == (2, 0.0, 40)
    assert hold.reason == "hold_mode_2_cutoff_floor"
    assert hold.executable is True
    assert store.mode == 2 and store.executable is False


def test_unchanged_situations_and_missing_floor():
    sc = d.mode_for_situation(d.SITUATION_SELF_CONSUME, floor_percent=15)
    assert (sc.mode, sc.executable) == (None, False)
    gc = d.mode_for_situation(d.SITUATION_GRID_CHARGE, floor_percent=None)
    assert (gc.mode, gc.power_kw, gc.cutoff_percent) == (2, None, None)
    dis = d.mode_for_situation(d.SITUATION_DISCHARGE_TO_FLOOR, floor_percent=15)
    assert (dis.mode, dis.power_kw, dis.cutoff_percent) == (2, None, 15)
    assert d.mode_for_situation("bogus", floor_percent=15).reason == "no_situation"
    for s in (d.SITUATION_HOLD, d.SITUATION_HOLD_STORE_PV):
        m = d.mode_for_situation(s, floor_percent=None)
        assert (m.mode, m.reason, m.executable) == (None, "floor_unknown", False)


def test_synthetic_model_mode_2_stores_nothing_mode_1_stores_to_headroom():
    assert d.pv_surplus_stored_kw(2, 0.0, 3.0, 5.0) == 0.0
    assert d.pv_surplus_stored_kw(1, 0.0, 3.0, 5.0) == 3.0
    assert d.pv_surplus_stored_kw(1, 0.0, 3.0, 1.5) == 1.5
    for mode in (1, 2):
        for surplus in (0.0, -1.0, 3.0):
            assert d.pv_surplus_stored_kw(mode, 0.0, surplus, 5.0) >= 0.0


def test_2027_regime_store_pv_hold_is_worth_more():
    export, imp = 0.02, 0.25
    surplus, headroom = 3.0, 5.0
    v2 = d.pv_store_value_eur(
        d.pv_surplus_stored_kw(2, 0.0, surplus, headroom), export, imp
    )
    v1 = d.pv_store_value_eur(
        d.pv_surplus_stored_kw(1, 0.0, surplus, headroom), export, imp
    )
    assert v2 == 0.0 and v1 > v2


def test_selector_reads_no_price():
    import inspect

    src = inspect.getsource(d.mode_for_situation).split('"""')[2]
    assert "price" not in src
