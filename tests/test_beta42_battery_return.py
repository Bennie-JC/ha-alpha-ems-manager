"""What the battery has recovered of what it cost, and what that figure rests on.

**The numerator is the correction, not an addition.** ``realized_net_value_eur``
equals ``TRUE - sum(p*min(I,N)) + sum(s*X)`` -- the household's whole position. It
subtracts an import bill no battery could have avoided and credits PV export that
needed no battery, so ``sum(p*min(I,N))`` dominates and the figure is structurally
negative for any household that imports anything. Shown to an operator as "battery
savings" it would have reported that the battery destroys value. Its own docstring is
accurate; the *name* was the problem. So the return is built on
``realized_battery_benefit_eur`` -- no-battery net cash less actual net cash -- and
these tests pin that nothing else can reach it.

**And the basis is published rather than smoothed over.** The import leg is genuinely
all-in cash: wholesale, market tax, sourcing markup and energy tax, VAT inclusive. The
export leg is, on a stock configuration, a wholesale reconstruction -- the source
publishes no feed-in price, the adjustment defaults to zero and the VAT flag to off.
The battery's benefit is mostly avoided import, so the error is small on this
installation and could be large on an export-heavy one. That is a reason to publish
the size of the reconstructed leg, not a reason to call it bounded.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_INVESTMENT_DATE,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_OTHER_ONE_TIME_CREDIT_EUR,
    REALIZED_BENEFIT_BASIS_VERSION,
)

TODAY = date(2026, 9, 1)


def _sealed(coordinator: Any, days: int, benefit_eur: float, *, end: date = TODAY):
    """Seal ``days`` consecutive days ending the day before ``end``."""
    from custom_components.alpha_ems_manager.storage import DayRecord

    for offset in range(1, days + 1):
        day = end - timedelta(days=offset)
        record = coordinator.store.days.get(day) or DayRecord(
            day=day, tz_key="Europe/Amsterdam"
        )
        record.note_final_benefit(
            finalized_at=f"{day.isoformat()}T00:20:00+00:00",
            benefit_eur=benefit_eur,
            basis_version=REALIZED_BENEFIT_BASIS_VERSION,
        )
        coordinator.store.days[day] = record


async def test_the_option_keys_reach_the_resolved_configuration(
    hass, setup_integration
) -> None:
    """**The wiring the other fixture substitutes past.**

    beta.21's lesson, in one test: the grid-charge margin was accepted by ``solve``,
    present in the config and published in diagnostics for a whole release while this
    reader was the missing link -- and stock installs never noticed, because the
    default was zero. These four default to *absent*, which fails the same way.
    """
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_BATTERY_INVESTMENT_EUR: 11000.0,
            CONF_BATTERY_SUBSIDY_EUR: 1000.0,
            CONF_OTHER_ONE_TIME_CREDIT_EUR: 250.0,
            CONF_BATTERY_INVESTMENT_DATE: "2026-05-01",
        },
    )
    await hass.async_block_till_done()

    config = SourceConfig.from_entry(setup_integration)

    assert config.battery_investment_eur == 11000.0
    assert config.battery_subsidy_eur == 1000.0
    assert config.other_one_time_credit_eur == 250.0
    assert config.battery_investment_date == "2026-05-01"


async def test_an_unset_investment_stays_none_rather_than_becoming_zero(
    setup_integration,
) -> None:
    """Absence has to survive all the way to the sensor.

    If it were coerced here, the reason the sensor publishes would be a lie about a
    figure that had already been turned into a number.
    """
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    config = SourceConfig.from_entry(setup_integration)

    assert config.battery_investment_eur is None
    assert config.battery_investment_date is None


# ===========================================================================
# absence is a different answer from zero
# ===========================================================================


# ===========================================================================
# the arithmetic
# ===========================================================================


# ===========================================================================
# the payback estimate, and its two refusals
# ===========================================================================


# ===========================================================================
# provenance -- never imply benefit was measured before it was
# ===========================================================================


# ===========================================================================
# the basis, published beside the figure
# ===========================================================================


# ===========================================================================
# the boundary -- nothing here may decide anything
# ===========================================================================


def test_the_investment_keys_are_absent_from_the_settings_fingerprint() -> None:
    """**Capital cost is not a marginal cost, and most of an installed battery is
    sunk.**

    That is the reasoning the three economic levers are already built on. A purchase
    price that could move a dispatch would be a category error, so the fingerprint is
    asserted to take named arguments and none of them is one of these four --
    structural, rather than a convention someone has to remember.
    """
    import inspect

    from custom_components.alpha_ems_manager.economic_snapshot import (
        fingerprint_settings,
    )

    accepted = set(inspect.signature(fingerprint_settings).parameters)

    assert accepted.isdisjoint(
        {
            CONF_BATTERY_INVESTMENT_EUR,
            CONF_BATTERY_SUBSIDY_EUR,
            CONF_OTHER_ONE_TIME_CREDIT_EUR,
            CONF_BATTERY_INVESTMENT_DATE,
        }
    )
    assert not [name for name in accepted if "investment" in name or "subsidy" in name]


def test_no_forecast_or_planner_term_reaches_the_return_figure() -> None:
    """**The boundary the whole release turns on, asserted by reading the source.**

    Every excluded term revalues on each refresh -- opening and closing inventory
    value, remaining-expected, the revaluation, the day total and all three
    ``model_terms`` -- so any one of them in the numerator would make a *lifetime*
    figure move without a day having passed. A behavioural test cannot catch the
    addition of a term that happens to be small today; reading what the method may
    mention can.
    """
    import inspect

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    # **Docstrings stripped.** Two of these methods explain at length *why* those
    # terms are excluded, and scanning the prose would find the words it is looking
    # for in the sentence that forbids them -- a test that fails on its own
    # documentation, and passes the moment somebody deletes the explanation.
    source = "".join(
        _code_only(inspect.getsource(getattr(AlphaEmsCoordinator, name)))
        for name in ("battery_return", "_trailing_benefit", "_payback_from")
    )

    for forbidden in (
        "opening_inventory_value_eur",
        "closing_inventory_value_eur",
        "realised_plus_remaining_value_eur",
        "remaining_expected_today_eur",
        "forecast_revaluation_eur",
        "total_economic_value_today_eur",
        "model_terms",
        "decision_advantage_eur",
        "realized_net_value_eur",
    ):
        assert forbidden not in source, forbidden


def _code_only(source: str) -> str:
    """Return the source with every docstring removed."""
    import ast
    import textwrap

    tree = ast.parse(textwrap.dedent(source))
    for node in ast.walk(tree):
        if not isinstance(
            node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Module
        ):
            continue
        body = node.body
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            node.body = body[1:] or [ast.Pass()]
    return ast.unparse(ast.fix_missing_locations(tree))
