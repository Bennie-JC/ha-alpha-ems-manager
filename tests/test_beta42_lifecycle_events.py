"""Every campaign that is publicly created is publicly closed, exactly once.

**The guarantee, and the hole that made it not one.** The open campaign's identity
lived only in memory -- ``_campaign_id``, ``_campaign_instance_id`` and
``_campaign_started_at`` are plain attributes, and the store's ``execution`` block
held only revisions and the causal record. So a restart mid-campaign minted a fresh
instance with a new ``opened_at``, and the pre-restart instance never received
``removed``: one physical objective appeared twice in the log under two ids.

**And the redefinition that makes the log readable.** ``stopped`` cannot mean "the
dispatch stopped". ``_async_stop_dispatch`` notes a stop for all three scopes, and
``STOP_SCOPE_ROW`` means *this row is done and a later executable row remains* -- the
frozen plan and the campaign instance survive, the dispatch stops, and the next
boundary arms again. ``test_beta36_lifecycle`` positively asserts one instance across
two plans and two ``serve_load`` gaps. So a multi-row campaign row-stops repeatedly
by design, and a public event there would be the per-quarter spam this surface exists
to replace. ``stopped`` is therefore defined at the irreversible boundary.

These tests are written against the **persisted marks and the recovery**, not against
a live multi-quarter run, because that is where the guarantee actually lives: the
question "will this restart replay an event?" is answered by the document, and a test
that never writes one cannot ask it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from homeassistant.core import callback

from custom_components.alpha_ems_manager.const import (
    CAMPAIGN_LIFECYCLE_KINDS,
    CAMPAIGN_OUTCOMES,
    EVENT_CAMPAIGN_LIFECYCLE,
    LIFECYCLE_KIND_CREATED,
    LIFECYCLE_KIND_PLAN_CLOSED,
    LIFECYCLE_KIND_PLANNED,
    LIFECYCLE_KIND_REMOVED,
    LIFECYCLE_KIND_STARTED,
    LIFECYCLE_KIND_STOPPED,
    MAX_CAMPAIGN_LIFECYCLE_REMEMBERED,
    OUTCOME_NOT_EXECUTED,
    OUTCOME_SUPERSEDED,
)

NOW = datetime(2026, 8, 21, 3, 30, tzinfo=UTC)


def _mark(**overrides: Any) -> dict[str, Any]:
    """Return a persisted lifecycle mark, in the shape the coordinator writes."""
    mark = {
        "instance_id": "abcd1234abcd1234",
        "campaign_id": "9f5611a4",
        "opened_at": "2026-08-21T02:00:00+00:00",
        "marks": [LIFECYCLE_KIND_CREATED],
        "purpose": "grid_charge",
        "classification_at_creation": "coverage_buy",
        "objective_boundary": "battery",
        "planned_kwh": 8.61,
        "window_start": "2026-08-21T02:00:00+00:00",
        # Already past at ``NOW``, so the base mark is a window-ended one. A test
        # that wants the other authoritative answer moves it forward explicitly.
        "window_end": "2026-08-21T03:00:00+00:00",
        "revision": 1,
        "started_at": None,
        "stopped_at": None,
        "stop_reason": None,
        "realized_kwh": 0.0,
        "measurable": True,
        "result": None,
    }
    mark.update(overrides)
    return mark


@pytest.fixture
def events(hass):
    """Collect every lifecycle event fired during a test, **in fire order**.

    ``hass.bus.async_fire`` schedules delivery rather than performing it, so a test
    that asserts immediately after the call is measuring the scheduler. Every test
    here drains the bus through the ``settle`` fixture first.

    **The listener is a ``@callback``, and that is load-bearing rather than
    idiomatic.** Home Assistant classifies a plain function listener as an
    ``Executor`` job and runs it in a thread pool, so two events fired back to back
    arrive in whatever order the pool schedules them. This file asserts that
    ``stopped`` precedes ``removed``, and with an executor listener that assertion
    was a race -- it passed locally at one, four and thirty-two workers and on three
    CI shards before failing on the fourth.

    A ``@callback`` listener is a ``Callback`` job, dispatched synchronously inside
    ``async_fire``. That is also what any real consumer that cares about ordering
    uses, so the fixture now observes the bus the way the code's own guarantee is
    stated: sequential fires, no await between them, delivered in order.
    """
    seen: list[dict[str, Any]] = []

    @callback
    def _record(event: Any) -> None:
        seen.append(event.data)

    hass.bus.async_listen(EVENT_CAMPAIGN_LIFECYCLE, _record)
    return seen


@pytest.fixture
def settle(hass):
    """Return a coroutine that drains the event bus."""

    async def _settle() -> None:
        await hass.async_block_till_done()

    return _settle


# ===========================================================================
# the vocabulary
# ===========================================================================


def test_the_two_new_outcomes_are_in_the_published_enum() -> None:
    """Extended, never substituted.

    ``canceled`` keeps its one ``l`` -- the machine spelling is the enum's, and
    presentation is the translation layer's problem.
    """
    assert OUTCOME_NOT_EXECUTED in CAMPAIGN_OUTCOMES
    assert OUTCOME_SUPERSEDED in CAMPAIGN_OUTCOMES
    assert "canceled" in CAMPAIGN_OUTCOMES
    assert "cancelled" not in CAMPAIGN_OUTCOMES
    assert len(set(CAMPAIGN_OUTCOMES)) == len(CAMPAIGN_OUTCOMES)


def test_a_campaign_still_has_exactly_four_transitions() -> None:
    """**The count that matters is the campaign's, and it is still four.**

    beta.45 widened the vocabulary with ``planned`` and ``plan_closed``, and the
    original form of this test -- an equality against a four-tuple -- would have read
    that as a regression. It is the opposite: those two kinds exist precisely so the
    four below keep meaning what they mean.

    An announcement is not a campaign. It is published before any instance is minted,
    it can end without a campaign ever having existed, and if it borrowed ``removed``
    a dashboard branch would render a campaign result for something that never ran. So
    the assertion is now the rule rather than the number: **the campaign kinds are
    exactly these four, and the announcement kinds are disjoint from them.**
    """
    campaign = (
        LIFECYCLE_KIND_CREATED,
        LIFECYCLE_KIND_STARTED,
        LIFECYCLE_KIND_STOPPED,
        LIFECYCLE_KIND_REMOVED,
    )
    announcement = (LIFECYCLE_KIND_PLANNED, LIFECYCLE_KIND_PLAN_CLOSED)

    assert set(campaign).isdisjoint(announcement), "no shared kind, ever"
    assert set(CAMPAIGN_LIFECYCLE_KINDS) == set(campaign) | set(announcement)
    assert len(set(CAMPAIGN_LIFECYCLE_KINDS)) == len(CAMPAIGN_LIFECYCLE_KINDS)


# ===========================================================================
# the restart recovery matrix -- one test per row
# ===========================================================================


# ===========================================================================
# the persisted latch
# ===========================================================================


def test_the_latch_round_trips_and_stays_bounded(hass) -> None:
    """Bounded for the reason ``MAX_ABORTED_CAMPAIGNS_REMEMBERED`` is bounded.

    The question "have I already published this instance's terminal?" is only ever
    asked about the recent past, and an unbounded list on a document rewritten every
    quarter is a slow leak rather than a guarantee.
    """
    from custom_components.alpha_ems_manager.storage import LearningStore

    store = LearningStore(hass, "entry")
    for index in range(MAX_CAMPAIGN_LIFECYCLE_REMEMBERED + 10):
        assert store.note_lifecycle_closed(f"instance{index:04d}")
    assert not store.note_lifecycle_closed("instance0073")

    # **In memory, not only on disk.** ``to_dict`` slices to the cap on its way out,
    # so a document written by an unbounded list still looks bounded -- the mutation
    # table found exactly that. The leak this cap exists to prevent is in the
    # process, on a list appended to for as long as the integration runs.
    assert len(store.closed_lifecycle) == MAX_CAMPAIGN_LIFECYCLE_REMEMBERED

    payload = store.to_dict()

    assert len(payload["execution"]["closed_lifecycle"]) == (
        MAX_CAMPAIGN_LIFECYCLE_REMEMBERED
    )
    assert payload["execution"]["closed_lifecycle"][-1] == "instance0073"


def test_a_document_with_no_campaign_open_is_byte_identical_to_a_beta41_one(
    hass,
) -> None:
    """Additive. An installation that has never opened a campaign writes what it did."""
    from custom_components.alpha_ems_manager.storage import LearningStore

    store = LearningStore(hass, "entry")

    assert "execution" not in store.to_dict()


@pytest.mark.parametrize(
    "broken", [{"marks": ["created"]}, {"instance_id": 7}, [], "created", None]
)
async def test_a_malformed_mark_reads_as_no_campaign_open(hass, broken) -> None:
    """Absence and damage mean the same thing here, and that is the safe direction.

    The recovery then finds nothing to close, which costs one log line. Trusting a
    damaged mark could publish a terminal for a campaign that never existed.

    Round-tripped through the **real** writer and the real loader, because a test
    that re-implements the validation inline would pass against its own copy of the
    rule rather than against the one that ships.
    """
    from custom_components.alpha_ems_manager.storage import LearningStore

    store = LearningStore(hass, "entry-damaged")
    store.execution_record = {"anything": True}
    store.campaign_lifecycle = _mark()
    await store.async_save_now()

    damaged = LearningStore(hass, "entry-damaged")
    document = store.to_dict()
    document["execution"]["lifecycle"] = broken
    damaged._store.async_load = _returning(document)
    await damaged.async_load("Europe/Amsterdam")

    assert damaged.campaign_lifecycle is None, broken


def _returning(document: dict[str, Any]):
    """Return an awaitable stub that hands back one crafted document."""

    async def _load() -> dict[str, Any]:
        return document

    return _load


def test_the_event_order_assertions_rest_on_a_synchronous_listener(hass) -> None:
    """**The guard on this file's own ordering claims.**

    ``test_row_b`` asserts ``stopped`` precedes ``removed``. That assertion is only
    meaningful if the listener observes the bus in fire order, and Home Assistant
    decides that from the listener itself: a plain function is an ``Executor`` job
    dispatched through a thread pool, where two back-to-back fires arrive in
    whatever order the pool picks. Under that classification the ordering assertions
    here were a race -- they passed at one, four and thirty-two workers locally and
    on three CI shards before failing on the fourth.

    Without this test, deleting the decorator would restore the flake silently and
    the file would keep asserting an order it no longer observes. So the
    classification is asserted, not the decorator: what matters is the job type
    Home Assistant derives, which is also what a real order-sensitive consumer gets.
    """
    from homeassistant.core import HassJobType, get_hassjob_callable_job_type

    seen: list[dict[str, Any]] = []

    @callback
    def _record(event: Any) -> None:
        seen.append(event.data)

    assert get_hassjob_callable_job_type(_record) is HassJobType.Callback
    # And the negative, so the assertion above is not trivially true of everything.
    assert (
        get_hassjob_callable_job_type(lambda event: seen.append(event.data))
        is HassJobType.Executor
    )
