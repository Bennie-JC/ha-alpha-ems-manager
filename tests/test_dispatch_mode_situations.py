"""Per-situation dispatch modes and the synthetic PV-aware mode model."""

from custom_components.alpha_ems_manager import dispatch as d

# ASSUMPTION (unconfirmed on the device): the community dispatch page
# https://projects.hillviewlodge.ie/alphaess/#dispatch, which is NOT official
# AlphaESS documentation, says mode 2 at power 0 pins battery power at 0 (PV
# surplus is exported) and mode 1 charges from PV only with discharge blocked.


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
