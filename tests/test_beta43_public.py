"""beta.43: what the public surface promises, and what it is judged against.

Two corrections, from the same live capture.

**The frozen target could under-state the campaign it belonged to.** A campaign opened
with a single published row, froze a 0.25 kWh target, and went on to run three rows
whose meter objectives summed to 1.50 kWh. It filed ``success`` at ``0.233 of 0.25``
beside 1.206 kWh of recorded export -- a true statement about a promise that had
stopped being the promise. The freeze exists so Stage A changing its mind cannot make
a shortfall retroactively successful; it was never meant to cap a campaign at whatever
fraction of itself happened to be published when it started.

**And nothing published the schedule ahead.** ``execution_targets`` has carried
absolute instants, a stable campaign identity and the executability verdict for
several releases, on no entity at all -- so a dashboard could only get at them by
parsing the diagnostics download.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    QUARTER_END_TARGET_REACHED,
    SHORTFALL_TARGET_REACHED,
    STOP_SCOPE_CAMPAIGN,
)

from .beta36_trace import drive_quarter, opens_at
from .test_beta36_lifecycle import (  # noqa: F401
    live_surface,
    start_the_charge_campaign,
)

pytestmark = pytest.mark.usefixtures("control_surface")

START = datetime(2026, 9, 5, 20, 30, tzinfo=UTC)


# ===========================================================================
# 1. the target may grow, and may never shrink
# ===========================================================================


@pytest.fixture(autouse=True)
def _no_forecast_error_guard(monkeypatch):
    """These tests are about campaign targets, not the load-above-forecast guard.

    The fixture site's load and the late entry into the row's catch-up rate both
    differ from the plan, which the guard would (correctly) read as forecast error.
    """
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.dispatch.CHARGE_LOAD_ABOVE_FORECAST_KW",
        float("inf"),
    )


async def _started(hass, config_data, frank, live_surface, monkeypatch):  # noqa: F811
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    await drive_quarter(hass, coordinator, live_surface, 0, ticks=6)
    assert coordinator._campaign_started_at is not None, "the witness: it started"
    assert coordinator._campaign_frozen_target_kwh is not None
    return coordinator


async def test_the_target_grows_when_the_campaign_does(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """More rows of the same campaign are published, and the promise follows them.

    *Mutation: drop the ``_grow_campaign_target`` call, or replace the ``max`` with
    an assignment guarded on ``is None``, and this fails.*
    """
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    frozen = coordinator._campaign_frozen_target_kwh
    grown = frozen + 1.25

    monkeypatch.setattr(coordinator, "_campaign_objective_kwh", lambda _cid: grown)
    coordinator._grow_campaign_target()

    assert coordinator._campaign_frozen_target_kwh == pytest.approx(grown)


async def test_the_target_never_shrinks(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """Stage A wanting less does not make a shortfall retroactively successful.

    This is the property the freeze was built for, and growth must not cost it.
    """
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    frozen = coordinator._campaign_frozen_target_kwh
    assert frozen > 0.1, "the witness: there is something to shrink"

    monkeypatch.setattr(
        coordinator, "_campaign_objective_kwh", lambda _cid: frozen * 0.25
    )
    coordinator._grow_campaign_target()

    assert coordinator._campaign_frozen_target_kwh == pytest.approx(frozen)


async def test_an_unpublished_campaign_cannot_move_the_target(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """``None`` means nobody published this campaign, and is not a number.

    ``_campaign_objective_kwh`` goes to some trouble to distinguish "this campaign
    sells nothing" from "nobody published it", and growth must not collapse the two.
    """
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    frozen = coordinator._campaign_frozen_target_kwh

    monkeypatch.setattr(coordinator, "_campaign_objective_kwh", lambda _cid: None)
    coordinator._grow_campaign_target()

    assert coordinator._campaign_frozen_target_kwh == pytest.approx(frozen)


async def test_growth_is_asked_only_of_the_open_started_instance(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """No identity, no growth -- which is what keeps a restart from inheriting one.

    ``_campaign_objective_kwh`` matches ``campaign_id`` on both of its branches, so
    another campaign's energy is not reachable from here at all; these two guards are
    what stop a *closed* or *unstarted* one being grown by a live publication.
    """
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    frozen = coordinator._campaign_frozen_target_kwh
    monkeypatch.setattr(coordinator, "_campaign_objective_kwh", lambda _cid: 99.0)

    coordinator._campaign_instance_id = None
    coordinator._grow_campaign_target()
    assert coordinator._campaign_frozen_target_kwh == pytest.approx(frozen), (
        "an attempt with no instance identity is not grown"
    )

    coordinator._campaign_instance_id = "restored"
    coordinator._campaign_started_at = None
    coordinator._grow_campaign_target()
    assert coordinator._campaign_frozen_target_kwh == pytest.approx(frozen), (
        "and neither is one that has not started: that is the opening read's job"
    )


async def test_the_terminal_is_judged_against_the_grown_target(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """The live shape: judged against the whole promise, not the opening fragment.

    Against the un-grown target this campaign reports success; against the campaign
    it actually became, it is partial -- and partial is the true answer.
    """
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    delivered = coordinator._quarter_battery_kwh
    assert delivered > 0.0, "the witness: the row moved energy"

    frozen = coordinator._campaign_frozen_target_kwh
    grown = frozen + delivered * 6.0
    assert grown > frozen, "the witness: the campaign really did grow"
    monkeypatch.setattr(coordinator, "_campaign_objective_kwh", lambda _cid: grown)
    coordinator._grow_campaign_target()

    await coordinator._async_end_quarter(
        opens_at(0) + timedelta(minutes=7),
        coordinator._pending_snapshot,
        QUARTER_END_TARGET_REACHED,
        SHORTFALL_TARGET_REACHED,
        stop_reason=EXECUTION_STOP_CAMPAIGN_COMPLETE,
        scope=STOP_SCOPE_CAMPAIGN,
    )
    terminal = coordinator._closed_campaign or {}
    assert terminal["objective_target_kwh"] == pytest.approx(grown, abs=1e-3)
    assert terminal["outcome"] == "partial", (
        "delivering a sixth of the promise is not a success"
    )


# ===========================================================================
# 2. the open campaign carries its join keys
# ===========================================================================


async def test_the_open_campaign_can_be_joined_to_its_own_events(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """``campaign_id`` is stable across attempts by design, so it cannot be the key."""
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    block = coordinator._open_campaign_block()

    assert block is not None
    assert block["campaign_id"] == coordinator._campaign_id
    assert block["campaign_instance_id"] == coordinator._campaign_instance_id
    assert block["campaign_instance_id"] is not None
    assert "campaign_end" in block


async def test_growth_happens_on_the_refresh_that_republishes_the_campaign(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,  # noqa: F811
    monkeypatch,
) -> None:
    """**The wiring, not just the rule.**

    ``_grow_campaign_target`` is correct in isolation and worth nothing unless the
    refresh actually calls it. This drives ``_note_campaign_progress`` -- the one
    site that advances the campaign lifecycle, once per refresh -- so removing the
    call is visible here even though the helper itself still works.

    *Mutation: replace the ``else`` branch with ``pass`` and this fails.*
    """
    coordinator = await _started(hass, config_data, frank, live_surface, monkeypatch)
    frozen = coordinator._campaign_frozen_target_kwh
    grown = frozen + 2.5

    monkeypatch.setattr(coordinator, "_campaign_objective_kwh", lambda _cid: grown)
    coordinator._note_campaign_progress(opens_at(0) + timedelta(minutes=8), None)

    assert coordinator._campaign_frozen_target_kwh == pytest.approx(grown), (
        "the refresh that republished a larger campaign grew its promise"
    )
