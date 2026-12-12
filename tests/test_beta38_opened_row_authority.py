"""beta.38 Gate 1: an opened frozen row is not withdrawn by absence.

**The 2026-09-01 incident, replayed, in both economic directions.**

A two-row ``net_export`` run was admitted at 20:15 for a 20:30-21:00 window. At
20:30:05 -- the very refresh its first row opened -- the Stage-A solve had moved the
export to tomorrow evening, so nothing affirmed the open row and ``carry_forward``
filed ``stage_a_hold`` against it: ``remaining_battery_kwh 4.827`` of a 5.0 kWh run.
The same refresh then armed 9.7 kW. A terminal for a run that was starting.

Two defects, either sufficient on its own:

1. ``carry_forward``'s withdrawal-by-absence is an unguarded terminal ``return``
   that cannot see the row is open -- and since Stage A's head is ``elapsed + 1``,
   *no* publication can describe an open row, so the last row of every run was
   unaffirmable by construction.
2. ``_plan_authority_holds`` demanded a persisted arm claim, which is written by an
   arm, which happens after the stop is decided in the same refresh. On the refresh
   a row opens the proof it asked for cannot exist.

**Both directions are tested, and they are not the same test.** A Sell's objective
is the *meter* export with battery discharge as a ceiling; a Buy's objective is
*battery charge* with grid import as a ceiling. The lifecycle is shared, the
objectives are not, and a fixture that only exercised one would leave the other's
domain unproven.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from .beta38_trace import (
    BOTH_INTENTS,
    moved_elsewhere,
    opens_at,
    publish,
    step_clock,
    target_for,
)
from .test_beta24_live_charge import (
    LiveSurface,
    step_once,
)

# ===========================================================================
# the harness
# ===========================================================================


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def open_the_row(hass, coordinator, live_surface, monkeypatch, *, intent: str):
    """Step into the refresh the first row opens on, with Stage A moved elsewhere."""
    publish(coordinator, monkeypatch, (moved_elsewhere(intent),))
    return await step_once(hass, coordinator, live_surface, **step_clock(0))


# ===========================================================================
# 1. the incident itself, both directions
# ===========================================================================


# ===========================================================================
# 2. admitted vs opened vs started -- three states, pinned independently
# ===========================================================================


# ===========================================================================
# 3. the objective domains, which are not shared
# ===========================================================================


# ===========================================================================
# 4. what the authority may never suppress
# ===========================================================================


# ===========================================================================
# 4b. the guards that defend paths no replay reaches
# ===========================================================================
#
# **Three invariants whose failure mode is unreachable today, and which are
# tested anyway.** Each is protected twice over, or guards a state the current
# lifecycle cannot construct -- so breaking one of them changes no replay, and a
# scenario test would pass against the broken code. That is precisely the case a
# mutation harness exists to find, and the honest answer is a direct test rather
# than a contrived scenario or a quietly dropped mutation.


@pytest.mark.parametrize("intent", BOTH_INTENTS)
def test_an_opened_schedule_is_returned_unchanged_not_re_derived(intent: str) -> None:
    """``carry_plan_verbose`` keeps an opened plan; it does not rebuild it.

    Rebuilding produces an *equal* schedule -- the carried run's target is
    immutable, so every economic figure survives -- and a different
    ``admitted_at``, because ``admit_plan`` stamps ``now``. That timestamp is what
    ``admission_key`` is derived from, and the abandonment latch is keyed on it:
    a schedule silently re-admitted every refresh can never be latched, because
    the key a teardown recorded names an admission that no longer exists.

    Unreachable in a replay for the good reason that the figures do all survive.

    *Mutation: drop the keep-clause and this fails.*
    """
    from datetime import timedelta

    from custom_components.alpha_ems_manager.execution import (
        admit,
        admit_plan,
        carry_plan_verbose,
        parse_target,
    )

    raw = target_for(intent)
    parsed = parse_target(raw)
    assert parsed is not None
    admitted_at = opens_at(-1)
    run = admit(parsed, admitted_at)
    plan = admit_plan(parsed, run=run, now=admitted_at)
    assert plan is not None and plan.has_opened(opens_at(0))

    later = opens_at(0) + timedelta(minutes=5)
    kept, refusal = carry_plan_verbose(
        plan,
        (raw,),
        later,
        run=run,
        executable_intents=frozenset({intent}),
    )

    assert refusal is None
    assert kept is not None
    assert kept.admitted_at == plan.admitted_at, "the schedule was re-derived"
    assert kept.admission_key == plan.admission_key
    # The witness: a rebuild would genuinely have moved it, so the equality above
    # is not true by accident of the clock.
    assert later != plan.admitted_at


# ===========================================================================
# 5. the structural fact that makes all of this necessary
# ===========================================================================


@pytest.mark.parametrize("intent", BOTH_INTENTS)
def test_a_runs_final_row_can_never_be_affirmed_once_it_opens(intent: str) -> None:
    """**Why withdrawal-by-absence was the ordinary state, not an edge case.**

    ``affirms`` needs a publication whose window starts at or before the carried
    window's end. Stage A's horizon head is ``elapsed + 1``, so once the *last* row
    has opened the earliest run Stage A can describe begins exactly at that end.

    **A first draft of this claimed no publication could ever affirm a final row,
    and the test disproved it.** One can: a run of the same intent beginning
    precisely where this one ends, which ``affirms``'s ``<=`` accepts and which is
    genuinely Stage A saying "and keep going". What is impossible is affirmation by
    a publication that starts *later* -- and "Stage A moved the work" is precisely
    that. So the final row survives only while Stage A keeps abutting it, and every
    other future it might choose reads as a withdrawal of something already running.
    Both halves are asserted, because only the pair makes the claim exact.
    """
    from datetime import timedelta

    from custom_components.alpha_ems_manager.execution import (
        admit,
        affirms,
        parse_target,
    )

    target = parse_target(target_for(intent))
    assert target is not None
    carried = admit(target, opens_at(-1))

    def head_at(moment):
        later = parse_target(
            target_for(
                intent,
                plan_id="a-later-solve",
                window_start=moment.isoformat(),
                window_end=(moment + timedelta(minutes=30)).isoformat(),
                quarter_schedule=[],
            )
        )
        assert later is not None
        return later

    # **The one head that can still affirm, and it is a continuation.** At the
    # refresh the final row opens, Stage A's head is exactly ``window_end`` -- so a
    # run of the same intent beginning precisely where this one ends *does* overlap
    # by ``affirms``'s ``<=``, and is affirmed. That is right: it is Stage A saying
    # "and keep going".
    assert affirms(carried, head_at(target.window_end)) is True

    # **Every head beyond it cannot, and "Stage A moved the work" is exactly that.**
    # One interval later is already unreachable, and the head only advances.
    for quarters_ahead in range(1, 8):
        head = target.window_end + quarters_ahead * timedelta(minutes=15)
        assert affirms(carried, head_at(head)) is False, head

    # The incident's own publication, four quarters out, is in that set.
    assert affirms(carried, parse_target(moved_elsewhere(intent))) is False


# ===========================================================================
# 6. the lifecycle field, which could not answer any of this before
# ===========================================================================
