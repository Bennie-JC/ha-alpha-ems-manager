"""``backup_reserve.unprotected_valuable_hold``: display-only diagnostics field."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.backup_reserve import (
    BackupReserveWriter,
    derive_unprotected_valuable_hold,
)

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import START
from .test_backup_reserve_writer import (
    MIN_WRITE_INTERVAL_S,
    PLAN_CAP,
    FakeHub,
    _Clock,
    _iso_step,
    _raise_and_unload,
    _writer,
)
from .test_financial_reserve_handover import _restarted_writer, _skip_coord

KEYS = {"active", "hold_value_eur", "reason", "since", "valuable_windows"}
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
NOW_ISO = NOW.isoformat()
LATER = (NOW + timedelta(hours=2)).isoformat()
EARLIER = (NOW - timedelta(hours=1)).isoformat()
INACTIVE = {
    "active": False,
    "hold_value_eur": None,
    "reason": None,
    "since": None,
    "valuable_windows": 0,
}


def _block(writer, now_iso=NOW_ISO):
    return diag.backup_reserve_block(writer, now_iso)["unprotected_valuable_hold"]


def _skip(writer, reason, loss, window=LATER, now_iso=NOW_ISO):
    writer.note_hold_skip(reason, window, "2026-12-19", loss, now_iso=now_iso)


# -- AC-1: always present ----------------------------------------------------


@pytest.mark.parametrize("writer", [None, object()])
def test_missing_or_unarmed_writer_has_the_inactive_shape(writer) -> None:
    block = diag.backup_reserve_block(writer, NOW_ISO)["unprotected_valuable_hold"]
    assert set(block) == KEYS
    assert block == INACTIVE


def test_a_fresh_writer_has_the_inactive_shape() -> None:
    assert _block(BackupReserveWriter()) == INACTIVE


# -- AC-2: reasons and threshold ----------------------------------------------


@pytest.mark.parametrize(
    ("reason", "loss", "active"),
    [
        ("hold_budget_spent", 0.5, True),
        ("hold_last_slot_reserved", 0.5, True),
        ("pending_daily_cap", 0.5, True),
        ("pending_interval", 0.5, False),
        ("hold_below_min_benefit", 0.5, False),
        ("hold_too_short", 0.5, False),
        ("hold_benefit_unknown", 0.5, False),
        ("hold_budget_spent", 0.09, False),
        ("hold_budget_spent", 0.10, True),
        ("hold_budget_spent", None, False),
    ],
)
def test_only_no_slot_reasons_of_at_least_ten_cent_are_active(
    reason, loss, active
) -> None:
    writer = BackupReserveWriter()
    _skip(writer, reason, loss)
    block = _block(writer)
    assert block["active"] is active
    if active:
        assert (block["reason"], block["hold_value_eur"]) == (reason, loss)
        assert block["since"] == NOW_ISO
    elif loss is None and reason == "hold_budget_spent":
        assert block == {**INACTIVE, "reason": "window_value_unknown"}
    else:
        assert block == INACTIVE


def test_the_largest_current_loss_supplies_value_and_reason() -> None:
    writer = BackupReserveWriter()
    _skip(writer, "hold_budget_spent", 0.2, window=LATER)
    _skip(writer, "pending_daily_cap", 0.7, window=LATER)
    _skip(writer, "hold_last_slot_reserved", 0.4, window=EARLIER)  # not current
    block = _block(writer)
    assert (block["reason"], block["hold_value_eur"]) == ("pending_daily_cap", 0.7)


def test_unparsable_window_is_never_active() -> None:
    entries = [
        {
            "reason": "hold_budget_spent",
            "window_until": "garbage",
            "estimated_loss_eur": 1.0,
        }
    ]
    assert derive_unprotected_valuable_hold(entries, NOW_ISO, None)[0] == INACTIVE


@requires_solver
@pytest.mark.parametrize(
    ("used", "reason", "benefit", "live"),
    [(2, "hold_last_slot_reserved", 2.34, None), (3, "hold_budget_spent", 0.12, 0.12)],
)
def test_coordinator_refusal_reaches_the_diagnostics_output(
    used, reason, benefit, live, monkeypatch
) -> None:
    # Without a live plan benefit the persisted one is never used (#5420).
    writer = _restarted_writer(used, benefit=benefit)
    _, run = _skip_coord(writer, live, monkeypatch)
    assert run(START) == {}
    block = _block(writer, START.isoformat())
    if live is None:
        assert block["active"] is False and block["hold_value_eur"] is None
        assert block["reason"] == "window_value_unknown"
        return
    assert block["active"] is True
    assert (block["reason"], block["hold_value_eur"]) == (reason, benefit)
    assert block["since"] == START.isoformat()


async def test_pending_daily_cap_through_the_writers_own_call() -> None:
    hub = FakeHub()
    writer, clk = _writer(hub), _Clock()
    for level in (60.0, 62.0, 64.0):
        await _iso_step(writer, clk, level)
        clk.t += MIN_WRITE_INTERVAL_S
        writer._clear_released()
        writer.drop_financial()
        await _iso_step(writer, clk, None)
        clk.t += MIN_WRITE_INTERVAL_S
        writer._clear_released()
    assert writer._real.financial_today == PLAN_CAP
    await _iso_step(writer, clk, 68.0, benefit=0.12)
    assert writer.last_decision_reason == "held_back:pending_daily_cap"
    now_iso = datetime.fromtimestamp(clk.t, UTC).isoformat()
    block = _block(writer, now_iso)
    assert block["active"] is True
    assert (block["reason"], block["hold_value_eur"]) == ("pending_daily_cap", 0.12)
    assert block["since"] == now_iso


async def test_pending_interval_through_the_writers_own_call_is_inactive() -> None:
    hub = FakeHub()
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S - 60.0  # inside the write interval
    await _iso_step(writer, clk, 60.0, benefit=0.12)
    assert writer.last_decision_reason == "held_back:pending_interval"
    holds = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert [e["reason"] for e in holds] == ["pending_interval"]
    now_iso = datetime.fromtimestamp(clk.t, UTC).isoformat()
    assert _block(writer, now_iso) == INACTIVE


# -- AC-3 / AC-4: current window and since ------------------------------------


def test_an_ended_window_on_the_same_day_is_inactive() -> None:
    writer = BackupReserveWriter()
    _skip(writer, "hold_budget_spent", 0.5, window=EARLIER)
    assert _block(writer) == INACTIVE


def test_since_is_stable_and_resets_when_the_window_ends() -> None:
    writer = BackupReserveWriter()
    _skip(writer, "hold_budget_spent", 0.5)
    first = _block(writer, (NOW + timedelta(minutes=5)).isoformat())
    second = _block(writer, (NOW + timedelta(minutes=5)).isoformat())
    assert first == second
    assert first["since"] == NOW_ISO
    after = (NOW + timedelta(hours=3)).isoformat()
    assert _block(writer, after) == INACTIVE
    assert writer._valuable_hold_since is None
    # A new refusal later starts a new ``since``.
    _skip(
        writer,
        "pending_daily_cap",
        0.5,
        window=(NOW + timedelta(hours=6)).isoformat(),
        now_iso=after,
    )
    assert _block(writer, after)["since"] == after


def test_since_stays_null_without_now_iso() -> None:
    writer = BackupReserveWriter()
    writer.note_hold_skip("hold_budget_spent", LATER, "2026-12-19", 0.5)
    block = _block(writer)
    assert block["active"] is True
    assert block["since"] is None


def test_day_roll_resets_the_field() -> None:
    writer = BackupReserveWriter()
    _skip(writer, "hold_budget_spent", 0.5)
    assert _block(writer)["active"] is True
    writer.note_hold_skip("hold_too_short", LATER, "2026-12-20", 1.0, now_iso=LATER)
    assert _block(writer) == INACTIVE
    assert writer._valuable_hold_since is None


# -- AC-5: no behaviour change ----------------------------------------------------


def test_existing_summary_is_unchanged_by_the_new_field() -> None:
    writer = BackupReserveWriter()
    _skip(writer, "hold_budget_spent", 0.5)
    summary = writer.snapshot(now_iso=NOW_ISO)["financial_write_summary"]
    assert set(summary) == {"low_benefit_writes", "hold_skips", "unprotected_holds"}
    assert summary["hold_skips"] == {"hold_budget_spent": 1}
    assert summary["unprotected_holds"] == [
        {
            "reason": "hold_budget_spent",
            "window_until": LATER,
            "estimated_loss_eur": 0.5,
            "estimated_loss_reason": None,
            "noted_at": NOW_ISO,
        }
    ]


# -- remaining share of the window (#5397) ------------------------------------

NOTED = "2026-12-31T11:45:00+00:00"
UNTIL = "2026-12-31T14:45:00+00:00"


def _entry(loss=0.62, noted=NOTED, until=UNTIL, reason="hold_budget_spent"):
    entry = {
        "reason": reason,
        "window_until": until,
        "estimated_loss_eur": loss,
        "estimated_loss_reason": None,
    }
    if noted is not None:
        entry["noted_at"] = noted
    return entry


@pytest.mark.parametrize(
    ("now", "value"),
    [
        ("2026-12-31T11:45:00+00:00", 0.62),
        ("2026-12-31T12:45:00+00:00", 0.4133),
        ("2026-12-31T14:15:00+00:00", 0.1033),
    ],
)
def test_value_shrinks_with_the_remaining_window(now, value) -> None:
    block, _ = derive_unprotected_valuable_hold([_entry()], now, None)
    assert block["active"] is True
    assert block["hold_value_eur"] == value
    assert block["valuable_windows"] == 1


@pytest.mark.parametrize(
    "now", ["2026-12-31T14:30:00+00:00", "2026-12-31T14:45:00+00:00"]
)
def test_value_below_the_minimum_is_inactive(now) -> None:
    block, since = derive_unprotected_valuable_hold([_entry()], now, "x")
    assert block == INACTIVE
    assert since is None


def test_four_entries_report_the_largest_once() -> None:
    entries = [
        _entry(reason="hold_budget_spent"),
        _entry(reason="hold_last_slot_reserved"),
        _entry(reason="pending_daily_cap"),
        _entry(reason="hold_budget_spent", until="2026-12-31T15:45:00+00:00"),
    ]
    now = "2026-12-31T12:45:00+00:00"
    block, _ = derive_unprotected_valuable_hold(entries, now, None)
    # Fourth entry: 180 of 240 min left -> 0.465, not summed with the rest.
    assert block["hold_value_eur"] == 0.465
    assert block["valuable_windows"] == 2
    same = derive_unprotected_valuable_hold(entries[:3], now, None)[0]
    assert same["hold_value_eur"] == 0.4133
    assert same["valuable_windows"] == 1


def test_entry_without_noted_at_keeps_its_full_loss() -> None:
    now = "2026-12-31T14:30:00+00:00"
    block, _ = derive_unprotected_valuable_hold([_entry(noted=None)], now, None)
    assert block["hold_value_eur"] == 0.62
    block, _ = derive_unprotected_valuable_hold([_entry(noted=UNTIL)], now, None)
    assert block["hold_value_eur"] == 0.62


def test_note_hold_skip_stores_noted_at_only_with_now_iso() -> None:
    writer = BackupReserveWriter()
    writer.note_hold_skip("hold_budget_spent", UNTIL, "2026-12-31", 0.62, now_iso=NOTED)
    writer.note_hold_skip("hold_too_short", UNTIL, "2026-12-31", 0.62)
    entries = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert entries[0]["noted_at"] == NOTED
    assert "noted_at" not in entries[1]


def test_block_through_writer_snapshot_shrinks() -> None:
    writer = BackupReserveWriter()
    writer.note_hold_skip("hold_budget_spent", UNTIL, "2026-12-31", 0.62, now_iso=NOTED)
    block = _block(writer, "2026-12-31T12:45:00+00:00")
    assert block["hold_value_eur"] == 0.4133
    assert block["valuable_windows"] == 1
    assert _block(writer, "2026-12-31T14:30:00+00:00") == INACTIVE


# -- #5386: a fresh read-back that already holds the battery ----------------------


def _spent(writer, readback, soc=78.4, fresh=True):
    """A writer with a spent-budget skip and a (fresh or stale) read-back."""
    _skip(writer, "hold_budget_spent", 0.65)
    writer.readback_pct = readback
    writer._last_soc = soc
    writer._now = 1000.0
    writer._readback_at = 1000.0 if fresh else 1000.0 - 10 * writer.probe_interval_s
    return writer


COVERED = {
    "active": False,
    "hold_value_eur": None,
    "reason": "readback_covers_hold",
    "since": None,
    "valuable_windows": 0,
}
ENTRY = [
    {
        "reason": "hold_budget_spent",
        "window_until": LATER,
        "estimated_loss_eur": 0.65,
    }
]


def test_pure_readback_holding_the_soc_covers_the_hold() -> None:
    assert derive_unprotected_valuable_hold(ENTRY, NOW_ISO, None, 78.0, 78.4) == (
        COVERED,
        None,
    )


def test_pure_low_or_absent_readback_stays_active() -> None:
    for readback in (40.0, None):
        block, _ = derive_unprotected_valuable_hold(
            ENTRY, NOW_ISO, None, readback, 78.4
        )
        assert block["active"] is True


def test_pure_readback_without_a_soc_stays_active() -> None:
    block, _ = derive_unprotected_valuable_hold(ENTRY, NOW_ISO, None, 78.0, None)
    assert block["active"] is True


def test_readback_covers_the_hold_through_the_block() -> None:
    block = _block(_spent(BackupReserveWriter(), 78.0))
    assert block == COVERED


def test_low_readback_stays_active_through_the_block() -> None:
    block = _block(_spent(BackupReserveWriter(), 40.0))
    assert block["active"] is True
    assert (block["reason"], block["hold_value_eur"]) == ("hold_budget_spent", 0.65)


@pytest.mark.parametrize("readback", [78.0, None])
def test_stale_or_absent_readback_is_unchanged_through_the_block(readback) -> None:
    block = _block(_spent(BackupReserveWriter(), readback, fresh=False))
    assert block["active"] is True
    assert (block["reason"], block["hold_value_eur"]) == ("hold_budget_spent", 0.65)


def test_covered_hold_keeps_the_summary_entry() -> None:
    writer = _spent(BackupReserveWriter(), 78.0)
    snap = writer.snapshot(now_iso=NOW_ISO)
    assert snap["unprotected_valuable_hold"] == COVERED
    assert [
        e["reason"] for e in snap["financial_write_summary"]["unprotected_holds"]
    ] == ["hold_budget_spent"]


async def test_readback_at_the_emergency_level_keeps_the_alarm() -> None:
    """Real resolver: a refused hold leaves ``target_pct`` at the emergency level."""
    hub = FakeHub()
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, None, soc=78.4)
    assert writer.target_pct is not None and writer.target_pct < 78
    assert writer.fresh_readback_pct() == writer.target_pct
    _skip(writer, "hold_budget_spent", 0.65)
    block = _block(writer, datetime.fromtimestamp(clk.t, UTC).isoformat())
    assert block["active"] is True
    assert block["reason"] == "hold_budget_spent"


def _uentry(loss, loss_reason=None, until=LATER, reason="hold_budget_spent"):
    return {
        "reason": reason,
        "window_until": until,
        "estimated_loss_eur": loss,
        "estimated_loss_reason": loss_reason,
    }


UNKNOWN = _uentry(None, "benefit_unknown")
WINDOW_UNKNOWN = {**INACTIVE, "reason": "window_value_unknown"}


def test_sub_threshold_entry_plus_unknown_entry_is_window_value_unknown() -> None:
    block, since = derive_unprotected_valuable_hold(
        [_uentry(0.04), UNKNOWN], NOW_ISO, None
    )
    assert block == WINDOW_UNKNOWN and since is None


def test_valuable_entry_plus_unknown_entry_stays_active() -> None:
    block, _ = derive_unprotected_valuable_hold([_uentry(0.10), UNKNOWN], NOW_ISO, None)
    assert block["active"] is True and block["hold_value_eur"] == 0.10


def test_covering_readback_does_not_hide_unknown_window() -> None:
    block, _ = derive_unprotected_valuable_hold(
        [UNKNOWN], NOW_ISO, None, readback_pct=90.0, soc_pct=50.0
    )
    assert block == WINDOW_UNKNOWN


def test_expired_unknown_entry_gives_the_empty_block() -> None:
    block, _ = derive_unprotected_valuable_hold(
        [_uentry(None, "benefit_unknown", until=EARLIER)], NOW_ISO, None
    )
    assert block == INACTIVE


def test_not_positive_entry_is_not_unknown() -> None:
    block, _ = derive_unprotected_valuable_hold(
        [_uentry(None, "benefit_not_positive")], NOW_ISO, None
    )
    assert block == INACTIVE


def test_active_entry_with_covering_readback_still_covered() -> None:
    block, _ = derive_unprotected_valuable_hold(
        [_uentry(0.5), UNKNOWN], NOW_ISO, None, readback_pct=90.0, soc_pct=50.0
    )
    assert block["reason"] == "readback_covers_hold" and block["active"] is False


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
