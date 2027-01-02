"""Tests for the per-quarter battery flow allocation record."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.ems.insight.battery_flow_allocation import (
    build_allocation_record,
)
from custom_components.alpha_ems_manager.ems.insight.battery_inventory_buckets import (
    BucketState,
    add_grid,
    add_pv,
    draw,
)

Q = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


FIELDS = [
    "schema",
    "quarter_start",
    "label",
    "charge_ac_kwh",
    "charge_dc_kwh",
    "grid_charge_kwh",
    "pv_charge_kwh",
    "discharge_dc_kwh",
    "discharge_from_grid_kwh",
    "discharge_from_pv_kwh",
    "battery_to_grid_kwh",
    "battery_to_house_kwh",
    "export_kwh",
    "import_price_eur_kwh",
    "export_price_eur_kwh",
    "soc_start_kwh",
    "soc_end_kwh",
    "loss_dc_kwh",
    "soc_source",
    "regime",
    "reason",
]


def _state(grid=4.0, pv=6.0) -> BucketState:
    return add_pv(add_grid(BucketState(), grid, 0.30), pv, 0.05)


def _rec(**kw):
    args = {
        "quarter_start": Q,
        "charge_dc_kwh": 2.0,
        "grid_share": 0.25,
        "discharge_dc_kwh": 1.0,
        "pre_state": _state(),
        "export_kwh": 0.4,
        "import_price": 0.3,
        "export_price": 0.05,
        "soc_start_kwh": 2.0,
        "soc_end_kwh": 3.0,
    }
    args.update(kw)
    return build_allocation_record(**args)


def _idle(**kw):
    from custom_components.alpha_ems_manager.const import (
        BATTERY_IDLE_QUARTER_NOISE_KWH,
    )

    return _rec(idle_noise_kwh=BATTERY_IDLE_QUARTER_NOISE_KWH, **kw)


def test_all_fields_present():
    r = _rec()
    for k in FIELDS:
        assert k in r
    assert r["reason"] is None


@pytest.mark.parametrize("share", [0.0, 0.1, 1 / 3, 0.5, 1.0])
def test_charge_split_sums(share):
    r = _rec(charge_dc_kwh=1.234567, grid_share=share)
    assert r["grid_charge_kwh"] + r["pv_charge_kwh"] == pytest.approx(
        r["charge_dc_kwh"], abs=1e-6
    )


def test_discharge_split_matches_draw_of_pre_state():
    pre = _state()
    r = _rec(pre_state=pre, discharge_dc_kwh=2.0)
    d = draw(pre, 2.0)
    assert r["discharge_from_grid_kwh"] == pytest.approx(d.grid_kwh)
    assert r["discharge_from_pv_kwh"] == pytest.approx(d.pv_kwh)
    assert r["discharge_from_grid_kwh"] + r["discharge_from_pv_kwh"] == (
        pytest.approx(2.0)
    )


def test_pre_state_differs_from_post_state_draw():
    pre = _state(grid=4.0, pv=6.0)
    post = add_pv(add_grid(pre, 3.0, 0.30), 0.0, 0.05)  # grid-only charge
    r = _rec(pre_state=pre, discharge_dc_kwh=2.0)
    post_draw = draw(post, 2.0)
    assert r["discharge_from_grid_kwh"] == pytest.approx(0.8)
    assert post_draw.grid_kwh != pytest.approx(r["discharge_from_grid_kwh"])


def test_unknown_draw_gives_none_with_reason():
    r = _rec(pre_state=BucketState(unknown_reason="unknown_flow"))
    assert r["discharge_from_grid_kwh"] is None
    assert r["discharge_from_pv_kwh"] is None
    assert "unknown_flow" in r["reason"]


def test_empty_battery_is_not_zero():
    r = _rec(pre_state=BucketState())
    assert r["discharge_from_grid_kwh"] is None
    assert r["discharge_from_pv_kwh"] is None
    assert r["reason"]


def test_battery_to_grid_bounds():
    r = _rec(export_kwh=5.0, discharge_dc_kwh=1.0)
    assert r["battery_to_grid_kwh"] == 1.0
    assert r["battery_to_house_kwh"] == 0.0
    r = _rec(export_kwh=0.0, discharge_dc_kwh=1.0)
    assert r["battery_to_grid_kwh"] == 0.0
    assert r["battery_to_house_kwh"] == 1.0


def test_missing_export():
    r = _rec(export_kwh=None)
    assert r["export_kwh"] is None
    assert r["battery_to_grid_kwh"] is None
    assert r["battery_to_house_kwh"] is None
    assert "unknown_export" in r["reason"]


def test_ac_charge_always_none_with_reason():
    for r in (_rec(), _rec(charge_dc_kwh=None)):
        assert r["charge_ac_kwh"] is None
        assert r["charge_ac_reason"] == "ac_charge_not_metered"


def test_no_meter_coverage():
    r = _rec(charge_dc_kwh=None)
    assert r["charge_dc_kwh"] is None
    assert r["grid_charge_kwh"] is None
    assert r["pv_charge_kwh"] is None
    assert "no_meter_coverage" in r["reason"]


def test_unknown_share_keeps_dc_charge():
    r = _rec(grid_share=None)
    assert r["charge_dc_kwh"] == 2.0
    assert r["grid_charge_kwh"] is None
    assert r["pv_charge_kwh"] is None
    assert r["reason"]


def test_does_not_mutate_state():
    pre = _state()
    before = (pre, pre.grid, pre.pv_kwh_dc, pre.shortfall_kwh)
    _rec(pre_state=pre, discharge_dc_kwh=3.0)
    assert (pre, pre.grid, pre.pv_kwh_dc, pre.shortfall_kwh) == before
    assert pre.total_kwh_dc == pytest.approx(10.0)


def test_label_and_regime_flip_at_netting_end():
    before = _rec(quarter_start=datetime(2026, 12, 31, 22, 45, tzinfo=UTC))
    after = _rec(quarter_start=datetime(2026, 12, 31, 23, 0, tzinfo=UTC))
    assert before["label"] == after["label"] == "estimated"
    assert before["regime"] == "netting"
    assert after["regime"] == "post_netting"


def test_negative_prices_are_kept():
    r = _rec(import_price=-0.05, export_price=-0.12)
    assert r["import_price_eur_kwh"] == -0.05
    assert r["export_price_eur_kwh"] == -0.12
    assert r["reason"] is None


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), True])
def test_unknown_prices_give_none_with_reason(bad):
    r = _rec(import_price=bad, export_price=bad)
    assert r["import_price_eur_kwh"] is None
    assert r["export_price_eur_kwh"] is None
    assert "unknown_import_price" in r["reason"]
    assert "unknown_export_price" in r["reason"]


def test_loss_is_charge_minus_discharge_minus_soc_change():  # AC-1
    r = _rec(
        charge_dc_kwh=1.0, discharge_dc_kwh=0.6, soc_start_kwh=2.0, soc_end_kwh=2.3
    )
    assert r["soc_start_kwh"] == 2.0 and r["soc_end_kwh"] == 2.3
    assert r["loss_dc_kwh"] == pytest.approx(0.1)
    assert r["reason"] is None


def test_negative_loss_is_kept_unclamped():  # AC-2
    r = _rec(
        charge_dc_kwh=1.0, discharge_dc_kwh=0.6, soc_start_kwh=2.0, soc_end_kwh=2.5
    )
    assert r["loss_dc_kwh"] == pytest.approx(-0.1)


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"charge_dc_kwh": None}, "no_meter_coverage"),
        ({"discharge_dc_kwh": None}, "unknown_discharge"),
        ({"soc_start_kwh": None}, "unknown_soc_start"),
        ({"soc_end_kwh": None}, "unknown_soc_end"),
    ],
)
def test_missing_input_gives_none_loss_with_reason(kw, reason):  # AC-2
    r = _rec(**kw)
    assert r["loss_dc_kwh"] is None
    assert reason in r["reason"].split(",")


def test_soc_arguments_are_optional():  # AC-2
    r = _rec(soc_start_kwh=None, soc_end_kwh=None)
    assert r["soc_start_kwh"] is None and r["loss_dc_kwh"] is None


def test_is_reason_only_needs_all_four_register_fields_none() -> None:
    from custom_components.alpha_ems_manager.ems.insight import (
        battery_flow_allocation as alloc,
    )

    is_reason_only = alloc.is_reason_only
    base = {
        "grid_charge_kwh": None,
        "pv_charge_kwh": None,
        "battery_to_grid_kwh": None,
        "battery_to_house_kwh": None,
    }
    assert is_reason_only(base)
    for name in base:
        assert not is_reason_only({**base, name: 0.0})
    assert not is_reason_only(None)


def test_no_soc_source_gives_split_reasons_and_never_a_zero_loss():  # AC-3
    r = _rec(soc_start_kwh=None, soc_end_kwh=None)
    assert r["loss_dc_kwh"] is None and r["soc_source"] is None
    assert r["reason"].split(",") == ["unknown_soc_start", "unknown_soc_end"]
    assert "unknown_soc" not in r["reason"].split(",")
    only_end = _rec(soc_start_kwh=2.0, soc_end_kwh=None)
    assert only_end["loss_dc_kwh"] is None
    assert "unknown_soc_end" in only_end["reason"].split(",")
    assert "unknown_soc_start" not in only_end["reason"].split(",")


def test_soc_source_is_nearest_when_either_boundary_is_nearest():  # AC-1
    both = _rec(soc_start_kwh=2.0, soc_end_kwh=2.3, soc_start_source="boundary")
    assert both["soc_source"] == "boundary"
    near = _rec(
        soc_start_kwh=2.0,
        soc_end_kwh=2.3,
        soc_start_source="boundary",
        soc_end_source="nearest",
    )
    assert near["soc_source"] == "nearest" and near["loss_dc_kwh"] is not None


@pytest.mark.parametrize("charge", [None, 0.0, 2.0])
@pytest.mark.parametrize("share", [None, 0.25, 1.5])
@pytest.mark.parametrize("discharge", [None, 1.0, 50.0])
@pytest.mark.parametrize("export", [None, 0.4])
@pytest.mark.parametrize("prices", [(None, None), (0.3, 0.05)])
@pytest.mark.parametrize("soc", [(None, None), (2.0, None), (None, 3.0), (2.0, 3.0)])
@pytest.mark.parametrize("state", [BucketState(), _state()])
def test_unknown_loss_or_flows_always_carry_a_reason(
    charge, share, discharge, export, prices, soc, state
):
    rec = _rec(
        charge_dc_kwh=charge,
        grid_share=share,
        discharge_dc_kwh=discharge,
        export_kwh=export,
        import_price=prices[0],
        export_price=prices[1],
        soc_start_kwh=soc[0],
        soc_end_kwh=soc[1],
        pre_state=state,
    )
    if rec["loss_dc_kwh"] is None:
        assert rec["reason"], rec
    if all(
        rec[k] is None
        for k in (
            "grid_charge_kwh",
            "pv_charge_kwh",
            "battery_to_grid_kwh",
            "battery_to_house_kwh",
        )
    ):
        assert rec["reason"], rec


def test_record_figures_are_unchanged_for_fixed_inputs():  # AC-6
    # Captured on the code before the legacy_no_reason change.
    assert _rec() == {
        "schema": "battery_flow_allocation_v1",
        "quarter_start": "2026-06-01T10:00:00+00:00",
        "label": "estimated",
        "charge_ac_kwh": None,
        "charge_ac_reason": "ac_charge_not_metered",
        "charge_dc_kwh": 2.0,
        "grid_charge_kwh": 0.5,
        "pv_charge_kwh": 1.5,
        "discharge_dc_kwh": 1.0,
        "discharge_from_grid_kwh": 0.4,
        "discharge_from_pv_kwh": 0.6,
        "battery_to_grid_kwh": 0.4,
        "battery_to_house_kwh": 0.6,
        "export_kwh": 0.4,
        "import_price_eur_kwh": 0.3,
        "export_price_eur_kwh": 0.05,
        "soc_start_kwh": 2.0,
        "soc_end_kwh": 3.0,
        "loss_dc_kwh": 0.0,
        "soc_source": "boundary",
        "source": "meter",
        "counter_battery_charge_kwh": None,
        "counter_battery_discharge_kwh": None,
        "regime": "netting",
        "reason": None,
    }


def test_counter_fields_and_reason_constants():  # AC-7
    from custom_components.alpha_ems_manager.ems.insight import (
        battery_flow_allocation as bfa,
    )

    assert bfa.REASON_COUNTER_UNAVAILABLE == "counter_unavailable"
    assert bfa.REASON_COUNTER_PENDING == "counter_pending"
    rec = _rec(
        counter_charge_kwh=0.5,
        counter_discharge_kwh=0.25,
        source=bfa.SOURCE_COUNTER_DELTA,
    )
    assert rec["source"] == "counter_delta"
    assert rec["counter_battery_charge_kwh"] == 0.5
    assert rec["counter_battery_discharge_kwh"] == 0.25
    assert _rec()["source"] == "meter"


# --- idle_noise (#5707) ------------------------------------------------------


def test_idle_quarter_without_export_was_unknown_export():  # AC-1
    """Reproduction: the allocation path (``build_allocation_record``).

    The runner only has an export figure when the grid-export accrual sampled
    the quarter. A quiet quarter with sparse updates has none, so the record
    used to end as ``unknown_export`` with ``export_kwh`` None although the
    measured flow was 0.01-0.02 kWh.
    """
    r = _idle(charge_dc_kwh=0.01, discharge_dc_kwh=0.01, export_kwh=None)
    assert "unknown_export" not in r["reason"].split(",")  # before the fix it was there


def test_idle_noise_keeps_measured_kwh_and_export_zero():  # AC-2
    r = _idle(charge_dc_kwh=0.01, discharge_dc_kwh=0.02, export_kwh=None)
    assert r["charge_dc_kwh"] == 0.01
    assert r["discharge_dc_kwh"] == 0.02
    assert r["export_kwh"] == 0.0
    assert r["battery_to_grid_kwh"] == 0.0
    assert r["battery_to_house_kwh"] == 0.02
    assert "idle_noise" in r["reason"].split(",")
    assert "unknown_export" not in r["reason"].split(",")


def test_idle_noise_threshold_constant_is_pinned():  # AC-6
    from custom_components.alpha_ems_manager.const import (
        BATTERY_IDLE_QUARTER_NOISE_KWH,
    )

    assert BATTERY_IDLE_QUARTER_NOISE_KWH == 0.03


@pytest.mark.parametrize(
    ("charge", "discharge", "idle"),
    [
        (0.0299, 0.0, True),
        (0.015, 0.015, True),  # exactly the threshold
        (0.0, 0.03, True),
        (0.02, 0.0101, False),  # just above
        (0.04, 0.0, False),
    ],
)
def test_idle_noise_threshold_edges(charge, discharge, idle):  # AC-3
    r = _idle(charge_dc_kwh=charge, discharge_dc_kwh=discharge, export_kwh=None)
    assert ("idle_noise" in r["reason"]) is idle
    assert ("unknown_export" in r["reason"].split(",")) is not idle
    if not idle:
        assert r["export_kwh"] is None


def test_known_export_is_never_replaced_by_idle_noise():
    r = _idle(charge_dc_kwh=0.01, discharge_dc_kwh=0.01, export_kwh=0.005)
    assert r["export_kwh"] == 0.005
    assert "idle_noise" not in (r["reason"] or "")


@pytest.mark.parametrize("kw", [{"charge_dc_kwh": None}, {"discharge_dc_kwh": None}])
def test_idle_noise_needs_both_measurements(kw):  # AC-4
    r = _idle(
        export_kwh=None, **{"charge_dc_kwh": 0.01, "discharge_dc_kwh": 0.01, **kw}
    )
    assert "idle_noise" not in r["reason"]
