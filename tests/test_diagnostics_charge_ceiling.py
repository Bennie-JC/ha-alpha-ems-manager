"""The charge_ceiling diagnostics block (#2378). Invented data only."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    ("options", "min_soc"),
    [
        ({}, 10.0),
        ({"emergency_reserve_enabled": True}, 20.0),
        ({"emergency_reserve_enabled": True}, 2.0),
    ],
    ids=["reserve_off", "on_not_raised", "on_raised"],
)
def test_charge_ceiling_block_flags_quarters_at_the_margin_ceiling(options, min_soc):
    """AC-4/5: the block reads the margin-adjusted bound; floors play no part."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.diagnostics import _charge_ceiling_block
    from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
        CHARGE_POWER_MARGIN_FRACTION,
    )

    from .test_lp_plan_series import _ceiling_view

    ceiling = 10.0 * (1.0 - CHARGE_POWER_MARGIN_FRACTION)
    cfg = SimpleNamespace(
        battery_max_charge_kw=10.0,
        battery_max_discharge_kw=10.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=min_soc,
    )
    coord = SimpleNamespace(
        config=cfg,
        achievable_power=None,
        lp_plan_view=lambda: _ceiling_view(ceiling),
    )
    block = _charge_ceiling_block(coord)
    assert block["margin_fraction"] == CHARGE_POWER_MARGIN_FRACTION
    assert block["ceiling_kw"] == round(ceiling, 3)
    assert block["quarters_at_ceiling"] == 4
    below = SimpleNamespace(
        **{**vars(coord), "lp_plan_view": lambda: _ceiling_view(ceiling - 0.5)}
    )
    assert _charge_ceiling_block(below)["quarters_at_ceiling"] == 0
    assert _charge_ceiling_block(SimpleNamespace(lp_plan_view=lambda: None)) is None
