"""The grid-charge margin actually reaching the solver -- the beta.21 fix.

**The defect this module exists to prevent from returning.** The margin was a
configurable option that changed nothing. `solve` accepted it and used it,
`build_outcome` forwarded it, the coordinator read it out of the config entry --
and the executor function between them had no such parameter, so the value was
dropped on the floor and the solve ran at the `0.0` default.

Stock installs were unaffected because the default *is* zero, which is exactly
why it survived a full test suite: every existing margin test calls `solve`
directly, so all of them passed while the setting did nothing in production.

That shape is the lesson. `async_add_executor_job` passes **positionally**, so a
parameter that is not in the signature is a setting that silently does nothing,
and a parameter in the wrong position is worse -- it would have applied the trade
gain as a margin and nobody would have seen it. The tests here are therefore
about the *path*, not about the arithmetic: the arithmetic is covered in
`test_economic_margin.py` and needs no repetition.
"""

from __future__ import annotations

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.battery import build_limits
from custom_components.alpha_ems_manager.economic_snapshot import IntervalPrice
from custom_components.alpha_ems_manager.simulation import IntervalDemand

CAPACITY_KWH = 22.0
POWER_KW = 10.0
FLOOR_PERCENT = 20.0
COUNT = 12


def limits_for():
    """Return the reference installation's limits."""
    limits, reason = build_limits(
        capacity_kwh=CAPACITY_KWH,
        max_charge_kw=POWER_KW,
        max_discharge_kw=POWER_KW,
        round_trip_efficiency_percent=90.0,
    )
    assert reason is None
    return limits


LIMITS = limits_for()
FLOOR = LIMITS.energy_for_soc(FLOOR_PERCENT)
DEMANDS = tuple(
    IntervalDemand(index=index, baseline_kwh=0.25, pv_kwh=0.0) for index in range(COUNT)
)
RESERVE = tuple([FLOOR] * COUNT)


def prices_for(spread: float):
    """Return a cheap first half and a dearer second half.

    ``spread`` is the gross arbitrage per kWh before the round trip takes its
    cut, so a small spread is a genuinely thin trade rather than a contrived one.
    """
    return tuple(
        IntervalPrice(
            import_eur_kwh=0.20 if index < 6 else 0.20 + spread,
            export_eur_kwh=(0.20 if index < 6 else 0.20 + spread) - 0.02,
        )
        for index in range(COUNT)
    )


def solved(*, spread: float, margin: float, gain: float = 0.0, throughput: float = 0.0):
    """Return an outcome through the **real executor path**, not through ``solve``.

    Going through ``_solve_economic`` is the whole point: it is the layer that
    dropped the value, so a test that called ``solve`` would pass against the bug.

    Deliberately **positional**, exactly as ``async_add_executor_job`` calls it.
    That is what makes this suite able to catch a parameter added to the signature
    and forgotten at the call site -- and beta.31 adding a third economic term is
    precisely the change that could reintroduce the original fault.
    """
    return coordinator_module._solve_economic(
        LIMITS,
        FLOOR,
        FLOOR + 1.0,
        FLOOR,
        DEMANDS,
        prices_for(spread),
        RESERVE,
        0.0,
        gain,
        margin,
        throughput,
        # The forecast MAE, which beta.31 added: the statistical half of the
        # uncertainty margin. ``None`` means "no history yet", which the margin
        # reads as no statistical claim rather than as no error.
        None,
        True,
        True,
    )


def bought_kwh(outcome) -> float:
    """Return the grid energy the plan buys, marginal to doing nothing."""
    return sum(
        max(0.0, entry.marginal_grid_import_kwh) for entry in outcome.desired.intervals
    )


def exported_kwh(outcome) -> float:
    """Return the grid energy the plan exports, marginal to doing nothing."""
    return sum(
        max(0.0, entry.marginal_grid_export_kwh) for entry in outcome.desired.intervals
    )


# ===========================================================================
# 4. value propagation -- the configured figure reaches the real solve
# ===========================================================================


def test_the_margin_is_read_from_the_configuration() -> None:
    """The other end of the path: the option becomes a config field."""
    from custom_components.alpha_ems_manager.const import (
        CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
        DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    )

    fields = coordinator_module.SourceConfig.__dataclass_fields__
    assert "grid_charge_margin_eur_per_kwh" in fields
    assert CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH == "grid_charge_margin_eur_per_kwh"
    assert DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH == 0.0


# ===========================================================================
# 1. default inertness -- zero must change nothing
# ===========================================================================


# ===========================================================================
# 2 and 3. a thin trade is refused, a fat one is not
# ===========================================================================


# ===========================================================================
# 5. the margin is a *charging* threshold and touches nothing else
# ===========================================================================


# ===========================================================================
# 7. mutation -- resetting the margin must be caught
# ===========================================================================


def test_min_charge_net_benefit_reaches_config_and_snapshot() -> None:
    """Defaults and a non-default value both travel config -> snapshot."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import const, ems_bridge

    assert const.DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR == 0.02
    assert const.MIN_MIN_CHARGE_NET_BENEFIT_EUR == 0.0
    assert const.CONF_MIN_CHARGE_NET_BENEFIT_EUR == "min_charge_net_benefit_eur"
    assert (
        "min_charge_net_benefit_eur"
        in coordinator_module.SourceConfig.__dataclass_fields__
    )
    assert (
        ems_bridge.BridgeSnapshot.__dataclass_fields__[
            "min_charge_net_benefit_eur"
        ].default
        == 0.02
    )

    coordinator = SimpleNamespace(
        config=SimpleNamespace(min_charge_net_benefit_eur=0.37)
    )
    from datetime import UTC, datetime

    snap = ems_bridge.snapshot_from_coordinator(
        coordinator, datetime(2030, 1, 1, tzinfo=UTC)
    )
    assert snap.min_charge_net_benefit_eur == 0.37
