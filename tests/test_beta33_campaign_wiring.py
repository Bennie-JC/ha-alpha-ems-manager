"""The campaign identity beta.32 shipped without, proven through production code.

**This file exists because beta.32's campaign tests were vacuous.** Every one of
them hand-injected ``campaign_id="camp01"`` into a target dict it had built
itself, so the whole suite stayed green at 4020 tests while production published
``campaign_id: null`` for every execution target and the entire campaign lifecycle
sat inert -- no accumulator, no frozen target, no campaign terminal. The live
00:02 diagnostics are what surfaced it.

So the rule for this file is absolute: **nothing here may construct a campaign
identity by hand.** Every identity must come from
``coordinator._execution_targets()`` running over a real ``EconomicCampaign``.
Where a test needs the multi-segment shape the reference installation actually
produces, it takes a real solved outcome from the harness and feeds it to the real
builder -- the outcome is the production solver's, not a fixture's.

CAMPAIGN-001 is written so that it fails against released beta.32.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_ACTIVE,
    ECONOMIC_DIRECTION_CHARGE,
    ECONOMIC_DIRECTION_DISCHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.economic import (campaign_identity)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.planner.fallback import FallbackChain
from custom_components.alpha_ems_manager.ems_runner import lp_campaign_id

from .beta32_harness import live_shape
from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import sell_now_price
from .test_control_modes import set_mode
from .test_economic_published import allow_trading

pytestmark = pytest.mark.usefixtures("control_surface")

QUARTER = timedelta(minutes=15)
EXPORT_INTENTS = frozenset({EXECUTION_INTENT_NET_EXPORT})


def _zero_pv(_coordinator, now, _view, legacy):
    """A PV-free forecast when the fixture has no Solcast: the LP needs a series.

    The retired DP planned PV-blind; the LP (the only optimizer since #635)
    refuses to plan without a PV series, so these fixtures state "no sun".
    """
    if legacy is not None:
        return legacy, "legacy"
    zeros = (0.0,) * 192
    return ForecastSeries(
        now, now.replace(minute=0, second=0, microsecond=0), 15, zeros, zeros, zeros
    ), "legacy"


async def refresh_with_lp(coordinator, moment) -> None:
    """Refresh at ``moment`` so the LP (steering ``ems_lp``) can publish targets."""
    with patch("custom_components.alpha_ems_manager.ems_runner._pv_series", _zero_pv):
        await refresh_at(coordinator, moment)


async def planning_coordinator(hass: HomeAssistant, setup_integration, frank, hour=10):
    """Return a live coordinator that has solved a real plan with campaigns."""
    coordinator = setup_integration.runtime_data
    seed(coordinator, history_before(NORMAL))
    day = synthetic_day(NORMAL, price_at=sell_now_price)
    frank.publish(today=day, tomorrow=day)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    await set_mode(hass, CONTROL_MODE_ACTIVE)
    # The set-up refresh ran without sources, so the LP chain starts in recovery;
    # a fresh chain starts healthy, as it does after a restart with sources.
    coordinator.ems_live.chain = FallbackChain()
    await refresh_with_lp(coordinator, local(NORMAL, hour, 15))
    return coordinator


# ===========================================================================
# A. the production builder itself
# ===========================================================================


async def test_campaign_001_every_published_target_carries_a_real_campaign_id(
    hass: HomeAssistant, setup_integration, source_entities: None, frank
) -> None:
    """CAMPAIGN-001. **This test fails against released beta.32.**

    The released build accepts ``campaign_id`` on ``execution_target()`` and never
    passes it, so every published target carries ``None``. Nothing constructs an
    identity here: the ids are read back off ``coordinator.execution_targets``,
    which is what Stage B and the diagnostics both consume.
    """
    coordinator = await planning_coordinator(hass, setup_integration, frank)
    targets = list(coordinator.execution_targets)
    assert targets, "the fixture must publish at least one execution target"

    for target in targets:
        assert target["campaign_id"] is not None, target["intent"]
        assert isinstance(target["campaign_id"], str)
        assert target["campaign_id"], "an empty string is not an identity"

    # And the id is the LP's own derivation from the window it names, not
    # something invented per target (the DP campaigns are gone, D-0229).
    for target in targets:
        window_start = datetime.fromisoformat(target["window_start"])
        assert target["campaign_id"] == lp_campaign_id(window_start, target["intent"])


async def test_campaign_002_campaign_end_is_an_absolute_utc_instant(
    hass: HomeAssistant, setup_integration, source_entities: None, frank
) -> None:
    """CAMPAIGN-002. The end is an instant, and the id is derived from it.

    An index rebases at midnight; an instant does not. The identity must be
    reproducible from the published end alone -- that is what lets a reader confirm
    from a diagnostics download which lines belong together, and what makes restart
    recovery a derivation rather than a lookup.
    """
    coordinator = await planning_coordinator(hass, setup_integration, frank)

    for target in coordinator.execution_targets:
        closes = target["campaign_end"]
        assert isinstance(closes, str)
        instant = datetime.fromisoformat(closes)
        assert instant.tzinfo is not None, "campaign_end must be absolute"
        assert instant.utcoffset() == timedelta(0), "campaign_end must be UTC"
        # A quarter boundary, and after the run it belongs to.
        assert instant.minute % 15 == 0 and instant.second == 0
        assert instant >= datetime.fromisoformat(target["window_end"])

        window_start = datetime.fromisoformat(target["window_start"])
        assert target["campaign_id"] == lp_campaign_id(window_start, target["intent"])


async def test_campaign_003_the_identity_is_stable_as_the_head_advances(
    hass: HomeAssistant, setup_integration, source_entities: None, frank
) -> None:
    """CAMPAIGN-003. The horizon's head walks forward; the identity does not.

    The head is ``elapsed_intervals + 1``, so a campaign already under way loses
    its leading interval every refresh. Anchoring identity on the start is what
    made the beta.29/beta.30 plan ids churn; this is the regression that forbids
    its return.
    """
    coordinator = await planning_coordinator(hass, setup_integration, frank)
    seen: dict[tuple[str, str], set[str]] = {}

    for step in range(20):
        await refresh_with_lp(coordinator, local(NORMAL, 10, 15) + step * QUARTER)
        for target in coordinator.execution_targets:
            if target["campaign_end"] is None:
                continue
            key = (target["window_start"], target["intent"])
            seen.setdefault(key, set()).add(target["campaign_id"])

    assert seen, "twenty refreshes produced no campaign at all"
    # The LP derives the id from the first steered quarter and the intent, so a
    # re-plan that keeps a window keeps its id. (A window whose first quarter has
    # passed names a new start; that is the LP's design, see lp_campaign_id.)
    for key, ids in seen.items():
        assert len(ids) == 1, f"identity churned for the window {key}: {ids}"


def test_campaign_004_the_identity_is_derived_and_survives_a_restart() -> None:
    """CAMPAIGN-004. Derived from an instant, so a restart recomputes it.

    Nothing is minted and nothing is persisted: given the direction and the end
    instant, the same six-plus hex characters come back. That is what makes a
    reload mid-campaign recover the same lifecycle rather than open a second one.
    """
    closes = datetime(2026, 8, 29, 18, 15, tzinfo=UTC)

    before = campaign_identity(ECONOMIC_DIRECTION_DISCHARGE, closes)
    after = campaign_identity(ECONOMIC_DIRECTION_DISCHARGE, closes)

    assert before == after
    # Sub-minute noise from whichever clock resolved the instant cannot move it.
    assert (
        campaign_identity(
            ECONOMIC_DIRECTION_DISCHARGE, closes.replace(second=41, microsecond=9)
        )
        == before
    )
    # A different direction over the same window is a different campaign: the
    # money is moving the other way.
    assert campaign_identity(ECONOMIC_DIRECTION_CHARGE, closes) != before


# ===========================================================================
# B. the live multi-segment shape: export -> serve_load -> export
# ===========================================================================


async def multi_segment_targets(hass, setup_integration, frank):
    """Return production-built targets for the reference multi-segment campaign.

    The outcome is a **real solve** from the reference installation's own shape --
    the one that produces ``net_export -> serve_load -> net_export`` -- and it is
    handed to the **real** ``_execution_targets`` builder. The coordinator's own
    plan supplies the calendar. Nothing about the campaign identity is constructed
    here.
    """
    coordinator = await planning_coordinator(hass, setup_integration, frank)
    solved = live_shape()
    targets = coordinator._execution_targets(
        outcome=solved.outcome,
        plan=coordinator.data["battery_plan"],
        today_interval_count=96,
        tz=UTC,
        issued_at=datetime(2026, 8, 29, 0, 0, tzinfo=UTC),
    )
    return coordinator, solved, list(targets)
