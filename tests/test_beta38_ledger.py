"""beta.38 Gate 3: the position identity reconciles, and only that identity.

**A caller that forgot an argument.**

``realized_window`` has accepted ``opening_inventory_value_eur`` since beta.35 and no
caller ever supplied one. So in production it was ``None``, and
``realised_plus_remaining_value_eur`` -- which needs it -- was ``None`` beside it. The
2026-09-01 download shows both nulls next to a perfectly populated
``closing_inventory_value_eur``. Nothing was wrong with the arithmetic; half of it
was never handed over.

The identity beta.38 completes::

    realised_plus_remaining_value_eur
        = realised_net_value_eur          measured / attributed
        + closing_inventory_value_eur     V(floor) - V(now),   planner-derived
        - opening_inventory_value_eur     V(floor) - V(open),  planner-derived

Both position terms come from **one curve -- this refresh's** -- so their difference
is what operating the battery achieved and carries no revaluation. Valuing the two
ends on different curves would fold "prices moved" into a figure labelled as
operational, which is the whole reason revaluation is deferred rather than
approximated.

And what does **not** go in it: ``decision_advantage_eur`` answers "the selected plan
against doing nothing, from now", measured against a per-interval idle baseline over
a forecast horizon. ``realised_net_value_eur`` is measured against a *no-battery*
counterfactual over elapsed intervals. Two different questions on two different
baselines; adding them is the forced identity beta.37 already forbids one layer down.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    LEDGER_BASES,
    LEDGER_BASIS_PLANNER_DERIVED,
)
from custom_components.alpha_ems_manager.realized import opening_inventory_kwh

from .test_beta24_live_charge import (
    LiveSurface,
)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def a_priced_day(hass, config_data, frank, live_surface, monkeypatch):
    """Return a coordinator with a priced civil day and a solved plan.

    **The beta.35 ledger fixture, reused rather than reinvented.** Every input the
    realised ledger needs is already persisted -- ``DayRecord`` keeps the measured
    series and ``PriceSnapshot`` keeps the prices -- and ``_measured_day`` writes
    them through ``record_interval`` exactly as a live installation files them,
    state-of-charge series included. That series is what the opening and closing
    inventories are read from, so a hand-poked record would be testing a shape
    production never produces.
    """
    from .forecast_helpers import NORMAL
    from .test_beta35_campaign_continuity import start_the_campaign
    from .test_beta35_ledger import _measured_day

    coordinator = await start_the_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    coordinator.store.days[NORMAL] = _measured_day(NORMAL)
    return coordinator


def ledger_of(coordinator):
    """Return the realised ledger for today, as diagnostics publishes it."""
    plan = (coordinator.data or {}).get("battery_plan")
    published = coordinator.realized_today(plan)
    assert published.get("available") is True, published
    return published["ledger"]


# ===========================================================================
# 1. the shared rule
# ===========================================================================


def test_the_opening_energy_has_exactly_one_definition() -> None:
    """**The rule both sides call, so neither can read the series differently.**

    The ledger *reports* the opening inventory and the coordinator has to *value*
    it, from two modules that cannot share code by design -- ``realized.py`` may not
    import the solver. Two independent readings of one series is exactly how a value
    comes to describe an energy nobody published, so there is one function.
    """
    assert opening_inventory_kwh(None) is None
    assert opening_inventory_kwh([]) is None
    assert opening_inventory_kwh([None, None]) is None
    # The first *usable* reading, not the first slot.
    assert opening_inventory_kwh([None, 4.2, 9.9]) == pytest.approx(4.2)
    assert opening_inventory_kwh([7.5, 1.0]) == pytest.approx(7.5)


# ===========================================================================
# 2. the identity
# ===========================================================================


# ===========================================================================
# 3. what the identity is not
# ===========================================================================


def test_the_position_values_are_still_planner_derived() -> None:
    """The two inventory values were ``planner_derived`` in beta.38, and still are.

    **The count moved deliberately in beta.39, and this is the note that says so
    rather than a diff nobody read.** beta.38 asserted ``len(LEDGER_BASES) == 5``
    and gave the reason: a revaluation term needs a basis of its own, and inventing
    one under time pressure from a live defect is how the wrong name gets frozen
    into a payload. beta.39 is the release that adds the term, so it is the release
    that adds the word -- ``revalued``, for the *same* energy valued on two
    different curves, which is neither a measurement nor a single-instant planner
    figure.

    What this test actually protects is unchanged and is the part that matters: the
    two figures whose difference beta.38's identity rests on are read off **one**
    curve at **one** instant, and if either were ever relabelled ``revalued`` that
    subtraction would stop meaning "what operating the battery achieved".
    """
    from custom_components.alpha_ems_manager.const import LEDGER_BASIS_REVALUED
    from custom_components.alpha_ems_manager.realized import _basis_map

    basis = _basis_map()
    assert basis["opening_inventory_value_eur"] == LEDGER_BASIS_PLANNER_DERIVED
    assert basis["closing_inventory_value_eur"] == LEDGER_BASIS_PLANNER_DERIVED
    # Seven since beta.42, which split ``forecast`` out of ``planner_derived``: a
    # closing inventory value is the optimiser's valuation of energy that *exists*,
    # while the remaining expected value is its estimate of energy that has not moved
    # yet. Both come from the planner and only one can still be falsified by the
    # weather, so one word for both told a reader nothing about which figure a cloudy
    # afternoon will move. The two figures asserted above keep their word.
    assert len(LEDGER_BASES) == 7, "the seventh word is beta.42's forecast basis"
    assert LEDGER_BASIS_REVALUED in LEDGER_BASES
    # Exactly one figure wears it, and it is the revaluation.
    revalued = [name for name, word in basis.items() if word == LEDGER_BASIS_REVALUED]
    assert revalued == ["today_accounting.forecast_revaluation_eur"], revalued
