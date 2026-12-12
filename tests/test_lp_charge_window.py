"""The published charge window on the LP route.

``grid_purchase_blocks`` turns the live execution targets into blocks of contiguous
purchasing quarters, and ``lp_plan_projection`` publishes only the first block as
``next_grid_purchase_at`` / ``next_grid_purchase_end_at``. A charge target may span
hours of free-solar absorption; the window must name the buying, not the span.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    MIN_EXECUTABLE_QUARTER_KWH,
)
from custom_components.alpha_ems_manager.coordinator import grid_purchase_blocks
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_plan_projection,
)

DAY = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
STEPS = 96


def at(quarter: int) -> datetime:
    """Return the instant a quarter index opens."""
    return DAY + timedelta(minutes=15 * quarter)


def row(quarter: int, *, grid: float, refused: str | None = None) -> dict:
    """Return one published quarter row."""
    return {
        "start": at(quarter).isoformat(),
        "end": at(quarter + 1).isoformat(),
        "not_executable": refused,
        "battery_kwh": 1.0,
        "grid_authorised_kwh": grid,
    }


def target(*rows, campaign="c-1", intent=EXECUTION_INTENT_GRID_CHARGE) -> dict:
    """Return one live execution target holding those rows."""
    return {
        "campaign_id": campaign,
        "intent": intent,
        "quarter_schedule": list(rows),
    }


def project(targets, *, head: int = 0) -> dict:
    """Run the LP projection with the horizon head at quarter ``head``."""
    steps = tuple(SimpleNamespace(soc_kwh=3.0) for _ in range(STEPS))
    view = LpPlanView(
        anchor=at(head),
        step_h=0.25,
        plan=SimpleNamespace(steps=steps),
        import_price=(0.2,) * STEPS,
        export_price=(0.05,) * STEPS,
        load_kwh=(0.2,) * STEPS,
        pv_kwh=(0.0,) * STEPS,
        soc0_kwh=3.0,
    )
    limits = SimpleNamespace(soc_for_energy=lambda energy: energy * 10.0)
    return lp_plan_projection(
        view,
        targets,
        limits,
        1.0,
        at(head),
        purchase_blocks=grid_purchase_blocks(targets),
    )


def test_one_contiguous_block_is_published_whole() -> None:
    rows = (row(q, grid=0.5) for q in range(28, 32))
    assert grid_purchase_blocks([target(*rows)]) == ((at(28), at(32)),)


def test_adjacent_quarters_across_targets_and_lists_form_one_block() -> None:
    # Two targets, the later one listed first: judged on instants, not on position.
    targets = [
        target(row(30, grid=0.5), row(31, grid=0.5)),
        target(row(28, grid=0.5), row(29, grid=0.5)),
    ]
    assert grid_purchase_blocks(targets) == ((at(28), at(32)),)


def test_a_gap_between_purchases_makes_two_blocks() -> None:
    rows = [row(29, grid=0.5)]
    rows += [row(q, grid=0.0) for q in range(30, 63)]
    rows += [row(64, grid=0.5)]
    blocks = grid_purchase_blocks([target(*rows)])
    assert blocks == ((at(29), at(30)), (at(64), at(65)))


def test_absorption_before_the_first_purchase_does_not_shift_the_start() -> None:
    rows = [row(q, grid=0.0) for q in range(20, 28)] + [row(28, grid=0.5)]
    assert grid_purchase_blocks([target(*rows)]) == ((at(28), at(29)),)


def test_absorption_after_the_last_purchase_does_not_shift_the_end() -> None:
    rows = [row(28, grid=0.5)] + [row(q, grid=0.0) for q in range(29, 40)]
    assert grid_purchase_blocks([target(*rows)]) == ((at(28), at(29)),)


def test_import_below_the_actuator_floor_forms_no_block() -> None:
    below = MIN_EXECUTABLE_QUARTER_KWH / 2
    assert grid_purchase_blocks([target(row(28, grid=below))]) == ()
    exact = MIN_EXECUTABLE_QUARTER_KWH
    assert grid_purchase_blocks([target(row(28, grid=exact))]) == ((at(28), at(29)),)


def test_a_below_floor_quarter_does_not_bridge_two_blocks() -> None:
    rows = [
        row(28, grid=0.5),
        row(29, grid=MIN_EXECUTABLE_QUARTER_KWH / 2),
        row(30, grid=0.5),
    ]
    blocks = grid_purchase_blocks([target(*rows)])
    assert blocks == ((at(28), at(29)), (at(30), at(31)))


def test_a_not_executable_row_buys_nothing_and_does_not_bridge() -> None:
    rows = [
        row(28, grid=0.5),
        row(29, grid=0.5, refused="below_actuator_resolution"),
        row(30, grid=0.5),
    ]
    blocks = grid_purchase_blocks([target(*rows)])
    assert blocks == ((at(28), at(29)), (at(30), at(31)))


def test_an_export_target_gives_no_block() -> None:
    rows = [row(q, grid=0.5) for q in range(28, 32)]
    export = target(*rows, intent=EXECUTION_INTENT_NET_EXPORT)
    assert grid_purchase_blocks([export]) == ()


def test_the_campaign_filter_limits_the_walk() -> None:
    targets = [
        target(row(28, grid=0.5), campaign="c-1"),
        target(row(40, grid=0.5), campaign="c-2"),
    ]
    assert len(grid_purchase_blocks(targets)) == 2
    assert grid_purchase_blocks(targets, campaign_id="c-1") == ((at(28), at(29)),)
    assert grid_purchase_blocks(targets, campaign_id="c-2") == ((at(40), at(41)),)
    assert grid_purchase_blocks(targets, campaign_id="other") == ()


def test_the_projection_publishes_only_the_first_block() -> None:
    rows = [row(29, grid=0.5)]
    rows += [row(q, grid=0.0) for q in range(30, 63)]
    rows += [row(64, grid=0.5)]

    payload = project([target(*rows)])

    assert payload["next_grid_purchase_at"] == at(29).isoformat()
    assert payload["next_grid_purchase_end_at"] == at(30).isoformat()


def test_a_pure_absorption_target_publishes_no_next_purchase() -> None:
    payload = project([target(*(row(q, grid=0.0) for q in range(28, 40)))])

    assert payload["next_grid_purchase_at"] is None
    assert payload["next_grid_purchase_end_at"] is None


def test_a_passed_block_leaves_the_horizon_and_the_next_becomes_next() -> None:
    early = [target(row(29, grid=0.5))]
    later = [target(row(64, grid=0.5))]

    first = project(early + later)
    assert first["next_grid_purchase_at"] == at(29).isoformat()

    # The next refresh publishes only what is still ahead.
    second = project(later, head=40)
    assert second["next_grid_purchase_at"] == at(64).isoformat()
    assert second["next_grid_purchase_end_at"] == at(65).isoformat()
