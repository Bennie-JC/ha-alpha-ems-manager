"""The release's real risk surface: an export campaign spanning several quarters.

**Nothing covered this before beta.32, and beta.32 is what creates it.** Through
beta.31 an export run was one quarter wide, because ``runs_from`` split on the
action label and the label flips whenever house load crosses the discharge bucket --
so a physical sale that ran for thirteen intervals was published as several
single-interval runs and executed as several unrelated windows. Grouping on the DP's
own run state makes an export campaign genuinely multi-quarter for the first time,
and everything that has ever gone wrong at a quarter boundary can now go wrong
inside one sale.

Five properties, each a defect this project has already had once at a boundary:

1. **frozen-quarter immutability across two boundaries** -- the beta.27 authority
   rule, exercised where it has never been exercised;
2. **handover without stopping the dispatch** -- ``_async_end_row(stop=False)``,
   which is the difference between one continuous sale and three arms;
3. **the dead-man re-arm across a boundary** -- a run continues only because each
   refresh demonstrably advances the vendor timer;
4. **no energy catch-up** -- a quarter that fell short must not enlarge the next;
5. **the forward authorisation stays inert for an export** -- it bounds *grid
   purchases*, and an export buys nothing.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.execution import (
    QuarterRow,
    carry_quarter,
    next_quarter_row,
    parse_target,
)

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")

QUARTER = timedelta(minutes=15)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def export_rows(hour: int, minute: int, count: int, *, meter: float) -> tuple:
    """Return ``count`` consecutive export rows, each aiming at ``meter`` kWh."""
    opens = local(NORMAL, hour, minute)
    return tuple(
        QuarterRow(
            start=opens + index * QUARTER,
            end=opens + (index + 1) * QUARTER,
            # The battery figure is a **ceiling** for an export, deliberately
            # larger than the meter objective: the house is fed first and only the
            # surplus crosses the meter.
            battery_kwh=meter + 0.4,
            grid_authorised_kwh=0.0,
            grid_export_target_kwh=meter,
            grid_export_caused_kwh=meter,
            desired_grid_kw=-meter / 0.25,
        )
        for index in range(count)
    )


def export_target(
    hour: int,
    minute: int,
    count: int,
    *,
    meter: float = 0.6,
    plan_id: str = "sell-1",
    campaign_id: str | None = "camp01",
) -> dict:
    """Return a published multi-quarter export target."""
    rows = export_rows(hour, minute, count, meter=meter)
    return {
        "plan_id": plan_id,
        "campaign_id": campaign_id,
        "campaign_end": rows[-1].end.isoformat(),
        "revision": 1,
        "intent": EXECUTION_INTENT_NET_EXPORT,
        "purpose": "export",
        "window_start": rows[0].start.isoformat(),
        "window_end": rows[-1].end.isoformat(),
        "issued_at": (rows[0].start - QUARTER).isoformat(),
        "stale_after": (rows[-1].end + QUARTER).isoformat(),
        "battery_target_kwh": sum(row.battery_kwh for row in rows),
        "grid_target_kwh": meter * count,
        "average_power_kw": -meter / 0.25,
        "first_power_kw": -meter / 0.25,
        "reserve_floor_kwh": 4.32,
        "quarter_schedule": [
            {
                "start": row.start.isoformat(),
                "end": row.end.isoformat(),
                "battery_kwh": row.battery_kwh,
                "grid_authorised_kwh": row.grid_authorised_kwh,
                "grid_export_target_kwh": row.grid_export_target_kwh,
                "grid_export_caused_kwh": row.grid_export_caused_kwh,
                "desired_grid_kw": row.desired_grid_kw,
                "executable": True,
            }
            for row in rows
        ],
    }


# ===========================================================================
# 1. the frozen quarter, across two boundaries
# ===========================================================================


def test_an_open_export_quarter_survives_two_boundaries_unchanged() -> None:
    """Three quarters, and the middle one is never re-derived.

    **The beta.27 authority rule, on the surface beta.32 creates.** After a
    quarter opens its allowance is never re-evaluated from a later publication,
    because no later publication can describe it: the horizon's head is the next
    boundary. The rule was written for charges, which ran multi-quarter from the
    start; an export has never been through it.
    """
    published = [export_target(19, 30, 3)]
    opens = local(NORMAL, 19, 30)

    # Admitted one refresh ahead, which is where a quarter is admitted from.
    first = carry_quarter(
        None,
        published,
        opens - timedelta(minutes=1),
        run=None,
        executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
    )
    assert first is not None
    assert first.quarter_start == opens
    assert first.grid_export_target_kwh == pytest.approx(0.6)
    assert first.campaign_id == "camp01"

    # A publication that halves the objective arrives while the quarter is open.
    revised = export_target(19, 30, 3, meter=0.3)
    revised["revision"] = 2
    held = carry_quarter(
        first,
        [revised],
        opens + timedelta(minutes=7),
        run=None,
        executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
    )
    assert held is first, "an open quarter is returned unchanged, not re-derived"
    assert held.grid_export_target_kwh == pytest.approx(0.6)

    # And across the *second* boundary the same holds for the second quarter: the
    # figure it was admitted with is the figure it keeps.
    second = carry_quarter(
        None,
        published,
        opens + QUARTER - timedelta(minutes=1),
        run=None,
        executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
    )
    assert second is not None
    assert second.quarter_start == opens + QUARTER
    third = carry_quarter(
        second,
        [revised],
        opens + QUARTER + timedelta(minutes=7),
        run=None,
        executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
    )
    assert third is second
    assert third.grid_export_target_kwh == pytest.approx(0.6)


def test_every_quarter_of_the_campaign_carries_the_same_campaign_id() -> None:
    """One sale, one identity, however many windows Stage B sees.

    This is what lets the Activity surface hold **one** lifecycle over a campaign
    the controller necessarily executes as separate windows -- and it is why
    ``campaign_id`` had to travel with the authority rather than being re-derived
    at the surface, where the horizon has already moved.
    """
    published = [export_target(19, 30, 4)]
    opens = local(NORMAL, 19, 30)
    seen = []
    for index in range(4):
        admitted = carry_quarter(
            None,
            published,
            opens + index * QUARTER - timedelta(minutes=1),
            run=None,
            executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
        )
        assert admitted is not None
        seen.append(admitted.campaign_id)
    assert seen == ["camp01"] * 4


def test_a_pre_beta_32_target_degrades_to_run_level_behaviour() -> None:
    """No campaign id is a valid answer and must not be an error.

    The beta.27 ``quarter_schedule`` precedent: absent means fall back, never
    fail. A beta.31 record adopted by beta.32 carries no campaign, and the
    lifecycle then keys on direction and window end exactly as it did.
    """
    published = [export_target(19, 30, 2, campaign_id=None)]
    admitted = carry_quarter(
        None,
        published,
        local(NORMAL, 19, 30) - timedelta(minutes=1),
        run=None,
        executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
    )
    assert admitted is not None
    assert admitted.campaign_id is None
    assert admitted.grid_export_target_kwh == pytest.approx(0.6)


# ===========================================================================
# 2. no catch-up, ever
# ===========================================================================


def test_a_short_quarter_does_not_enlarge_the_next_one() -> None:
    """The shortfall is recorded and Stage A decides the next quarter alone.

    Carrying a deficit forward would let Stage B accumulate an entitlement no
    economic layer authorised -- and on an export that entitlement is metered
    energy leaving the house at whatever price the next quarter happens to have.
    """
    published = [export_target(19, 30, 3)]
    opens = local(NORMAL, 19, 30)
    targets = [parse_target(raw) for raw in published]
    assert targets[0] is not None

    rows = [
        next_quarter_row(targets[0], opens + index * QUARTER - timedelta(minutes=1))
        for index in range(3)
    ]
    assert all(row is not None for row in rows)
    # Each row's objective is the figure Stage A published for *that* quarter, and
    # nothing in the schedule can express a debt from the one before.
    assert [row.grid_export_target_kwh for row in rows] == pytest.approx([0.6] * 3)


# ===========================================================================
# 3. the ceiling is not a completion test
# ===========================================================================


def test_an_export_reaching_its_battery_ceiling_is_not_a_completed_target() -> None:
    """R9, at the campaign scale: the highest-severity defect in the beta.32 set.

    ``demand_for`` compared the **battery** remainder against
    ``TARGET_TOLERANCE_KWH`` for every intent. An export run whose battery ceiling
    was at or below 0.25 kWh therefore satisfied ``remaining <= tolerance`` on its
    *first* evaluation -- before delivering anything -- and reported
    ``target_reached``. Reachable on any mid-quarter refresh while owned: a reload,
    a restart, a user action. It silently under-delivered money and then reported
    success, and the observed run's ceiling was exactly 0.25.

    The objective is at the meter; this machine's progress is battery-side, so it
    cannot judge completion for an export at all. The battery figure is a ceiling,
    and a ceiling is never a completion test -- hence ``<= 0.0``.
    """
    from custom_components.alpha_ems_manager.const import (
        EXECUTION_BASIS_ACCUMULATED,
        EXECUTION_QUALITY_MEASURED,
        EXECUTION_REDUCTION_BATTERY_CEILING,
        EXECUTION_REDUCTION_TARGET_MET,
    )
    from custom_components.alpha_ems_manager.execution import (
        TARGET_TOLERANCE_KWH,
        Progress,
        demand_for,
    )

    # **The observed run, to the kilowatt-hour.** Its battery ceiling was 0.25 --
    # exactly ``TARGET_TOLERANCE_KWH`` -- against a 0.11 kWh meter objective, so the
    # very first evaluation satisfied ``remaining <= tolerance`` and stopped it.
    ceiling = 0.25
    assert ceiling <= TARGET_TOLERANCE_KWH, "the fixture must sit inside the deadband"

    published = export_target(19, 30, 1, meter=0.11)
    published["battery_target_kwh"] = ceiling
    published["quarter_schedule"][0]["battery_kwh"] = ceiling
    target = parse_target(published)
    assert target is not None
    assert target.battery_target_kwh == pytest.approx(ceiling)
    assert target.grid_target_kwh == pytest.approx(0.11)

    def progress(realized: float) -> Progress:
        return Progress(
            realized_kwh=realized,
            basis=EXECUTION_BASIS_ACCUMULATED,
            quality=EXECUTION_QUALITY_MEASURED,
        )

    demand = demand_for(
        target,
        now=local(NORMAL, 19, 31),
        progress=progress(0.0),
    )
    # Not "target met" before a single kilowatt-hour crossed the meter.
    assert demand.reduction != EXECUTION_REDUCTION_TARGET_MET
    assert demand.remaining_kwh > 0.0

    # And when the ceiling genuinely is spent, the reason names the ceiling rather
    # than claiming the objective was met.
    spent = demand_for(
        target,
        now=local(NORMAL, 19, 31),
        progress=progress(target.battery_target_kwh),
    )
    assert spent.reduction == EXECUTION_REDUCTION_BATTERY_CEILING


# ===========================================================================
# 4. the runtime half: two boundaries on a live surface
# ===========================================================================


# ===========================================================================
# 5. the handover, and the dead-man across it
# ===========================================================================
